"""Identities and what each keeps. Run evidence and executable learning libraries stay apart.

An identity is a folder, $HARNESS_HOME/agents/<id>/, whose `id` (its folder name) never
changes after creation; the first one is `default`:

    IDENTITY.md     its display name (any language, changed with rename)
    beginning.json  the text its world began with, or will begin with, if it was given one
    SOUL.md         that text as earlier versions had it
    accessories.json  a copy of what the Agent wears in its world, for the pictures of it while that is not open
    world/          its world, unless whoever created it chose another directory: the files of the Agent, which works there, and in
                    `.harness-world/` what the world keeps of its other objects, as the App and the Agent
    sessions/main/  the files sent in the conversation at the frontends, and the model chosen there
    identity.json   machine data only: format, public key, model choice, and where its world is if that is not world/
    settings.toml   its own values of the settings that apply per identity (agent.*), over
                    the global ones in config.toml
    usage/          its spending account (harness.sdk.spending): one ledger a day
    avatar.png      optional

Its private key sits next to the folders, in agents/.keys/<id>.json (readable by the user
only), and never goes into a share. agents/.current names the current identity
(harness agent use). One identity lives in one host at a time: a process that runs it
holds agents/<id>/.life.lock; another process of the same data directory attaches to that
life, one of another data directory is refused until the holder ends (the system releases
the lock of a process that died).

What earlier versions kept there besides stays as it is. USER.md, memory/ and what was said, in sessions/, come into the
world once (runtime.earlier_files); the rest (tree/, skills/, worktrees/ and others) is read by nothing here."""
import base64
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time
import tomllib
from harness.sdk import atomic_read_text, atomic_write
from harness.sdk import file_lock
from harness.sdk import home, data
from harness_agent.safety import keys

_log = logging.getLogger(__name__)


FORMAT = 2
BEGINNING = "beginning.json"
ACCESSORIES = "accessories.json"
WORN_PICTURE = "picture.png"  # the picture that is worn, beside that

# In the directory of a world: what the world keeps of its objects that is no file of its own. It is no object, and nor is anything whose name at the top
# level begins so, as what was put aside because it could not be read. CHOICE, REPLACEABLE: the name.
STORAGE = ".harness-world"



# Called with an identity's directory after one of its settings is written in this process, so a
# life that sleeps until its next due instant re-reads its modes at once.
_SETTINGS_LISTENERS: list = []


def add_settings_listener(listener) -> None:
    """Call `listener(identity_directory)` after every `Identity.set_setting` in this process."""
    if listener not in _SETTINGS_LISTENERS:
        _SETTINGS_LISTENERS.append(listener)


def remove_settings_listener(listener) -> None:
    if listener in _SETTINGS_LISTENERS:
        _SETTINGS_LISTENERS.remove(listener)


def _tell_settings_listeners(directory: Path) -> None:
    for listener in list(_SETTINGS_LISTENERS):
        try:
            listener(directory)
        except Exception:
            pass


# The lives of this process that have been started and not closed, by the folder of the identity.
_STARTED: dict = {}


def life_started(directory: Path, life) -> None:
    _STARTED[str(directory.resolve())] = life


def life_closed(directory: Path) -> None:
    _STARTED.pop(str(directory.resolve()), None)


def started_life(directory: Path):
    """The life of the identity in this folder, if it goes on in this process, else None."""
    return _STARTED.get(str(directory.resolve()))


class WorkspaceError(ValueError):
    """A folder that cannot be the work directory of an identity: why, and what to do."""

    def __init__(self, message, fix="choose an empty folder"):
        super().__init__(message)
        self.fix = fix


class IdentityError(ValueError):
    """An identity that cannot be used as asked: missing, several to choose from, alive
    elsewhere."""


def is_identifier(value) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value) is not None


def identifier(value):
    if not is_identifier(value):
        raise ValueError("identity/session IDs are 1-64 letters, digits, underscores or hyphens, and start with a letter or digit")
    return value


def read(path, default, *, recover=False):
    if not path.exists():
        return default
    try:
        return json.loads(atomic_read_text(path))
    except FileNotFoundError:
        return default
    except ValueError:
        if recover:
            return default
        raise


def save(path, value):
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n", private=True)


def agents_root(root=None) -> Path:
    return Path(root) if root is not None else home() / "agents"


def identities(root=None) -> list:
    """The ids of the identities here, sorted."""
    base = agents_root(root)
    if not base.is_dir():
        return []
    return sorted(path.name for path in base.iterdir()
                  if path.is_dir() and not path.name.startswith(".") and (path / "identity.json").is_file())


def overlaps(one: Path, other: Path) -> bool:
    """Whether two folders are the same, or one is in the other."""
    return one == other or one in other.parents or other in one.parents


def is_storage(name: str) -> bool:
    """Whether a name at the top level of the directory of a world is kept for the world itself."""
    return name.lower().startswith(STORAGE)


def has_storage(directory: Path) -> bool:
    """Whether a world is, or was, in this directory."""
    try:
        with os.scandir(directory) as entries:
            return any(is_storage(entry.name) for entry in entries)
    except OSError:
        return False


def work_directory_over(folder: Path, root=None, *, besides: str | None = None) -> tuple[str, Path] | None:
    """The id of an identity, not of the one `besides`, and the directory of its world, that is this folder, is in it, or contains it."""
    for id in identities(root):
        if id == besides:
            continue
        try:
            found = Identity(id, root=root, create=False).world_directory
        except (OSError, ValueError):
            continue
        if overlaps(folder, found):
            return id, found
    return None


def connected_folder_over(folder: Path, root=None) -> tuple[str, Path] | None:
    """The id of an identity and a folder of this computer that is connected in the Terminal of its world, which is this folder, is in it, or
    contains it."""
    from harness_agent.runtime.life_terminal import connected_folders

    return next(((id, found) for id in identities(root) for found in connected_folders(Identity(id, root=root, create=False)) if overlaps(folder, found)), None)


def usable_work_directory(target, root=None, *, besides: str | None = None) -> Path:
    """The directory at `target`, if the world of a new identity can be there; else a WorkspaceError. What is in it would be an object of that world, so it is
    empty or not there yet, and no other world, no connected folder and nothing that the host writes itself is in it or around it. `besides` is
    the identity whose world it is to have."""
    given = Path(str(target).strip()).expanduser()
    if not given.is_absolute():
        raise WorkspaceError(f"the work directory {given} is not an absolute path", "give the whole path of an empty folder")
    directory, agents = given.resolve(), agents_root(root).resolve()
    if directory.exists() and not directory.is_dir():
        raise WorkspaceError(f"{directory} is not a folder")
    if directory == agents.parent or directory in agents.parent.parents or overlaps(directory, agents):
        raise WorkspaceError(f"{directory} has data of The Harness", "choose an empty folder outside of it")
    # The files there are objects of this world, and the worlds of two identities share nothing.
    if (found := work_directory_over(directory, root, besides=besides)) is not None:
        other_id, other = found
        raise WorkspaceError(f"{directory} is the work directory of Ghost Bot {other_id!r}" if directory == other else
                             f"{directory} overlaps {other}, the work directory of Ghost Bot {other_id!r}")
    # What is in a folder that was connected is no object of any world.
    if (found := connected_folder_over(directory, root)) is not None:
        other_id, other = found
        raise WorkspaceError(f"{directory} {'is' if directory == other else f'overlaps {other}, which is'} connected in the Terminal of Ghost Bot {other_id!r}",
                             "choose another folder, or disconnect that one first")
    if directory.is_dir() and any(directory.iterdir()):
        raise WorkspaceError(f"{directory} is not empty", "choose an empty folder; one with files can be connected in the Terminal")
    return directory


def first(root=None) -> str | None:
    """Make the first identity, `default`, when there is none yet; its id then, else None.
    A new user has one identity from the first start on, in every frontend."""
    if identities(root):
        return None
    return Identity("default", root=root).id


def current(root=None):
    """The current identity (harness agent use), or None when none is chosen or it is gone."""
    path = agents_root(root) / ".current"
    name = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
    return name if name in identities(root) else None


def use(name, root=None) -> None:
    if name not in identities(root):
        raise IdentityError(f"no identity {name!r}: the-harness agent new {name}")
    atomic_write(agents_root(root) / ".current", name + "\n")


def resolve(name=None, *, root=None, ask=None, allow_retired=False) -> str:
    """The id a command acts on: `name` (--identity); else the current identity; else the
    only one. With several and none chosen, `ask(ids)` picks one (a terminal) or, without
    it, IdentityError (a script): nothing is guessed. With none at all, `default` is created.
    One that was retired here (it moved to another computer) is refused, saying so, unless
    `allow_retired` is true."""
    chosen = _resolve(name, root=root, ask=ask)
    if not allow_retired:
        check_here(agents_root(root) / chosen)
    return chosen


RETIRED = "retired.json"


def check_here(directory) -> None:
    """IdentityError when the identity in `directory` was retired on this computer
    (harness agent retire): it has moved and lives elsewhere now."""
    gone = read(Path(directory) / RETIRED, None)
    if gone is not None:
        ident = Path(directory).name
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(gone.get("time") or 0))
        raise IdentityError(f"identity {ident} has moved to another computer (retired here {when}); "
                            f"it no longer lives on this one. To re-enable it here, run "
                            f"the-harness agent unretire {ident} (or restore a backup with "
                            f"the-harness agent restore FILE)")


def _resolve(name=None, *, root=None, ask=None) -> str:
    found = identities(root)
    if name:
        identifier(name)
        if name in found:
            return name
        if name == "default" and not found:
            return Identity("default", root=root).id
        raise IdentityError(f"no identity {name!r}" + (f" (there are: {', '.join(found)})" if found else "")
                            + f": the-harness agent new {name}")
    if not found:
        return Identity("default", root=root).id
    chosen = current(root)
    if chosen:
        return chosen
    if len(found) == 1:
        return found[0]
    if ask is None:
        raise IdentityError(f"several identities ({', '.join(found)}) and none chosen: give --identity ID, "
                            "or choose one with the-harness agent use ID")
    picked = ask(found)
    if picked not in found:
        raise IdentityError("no identity chosen")
    return picked


def terminal_choice(found):
    """Ask on a terminal which identity to use (resolve's ask)."""
    import sys
    print("Several identities; which one?", file=sys.stderr)
    for index, name in enumerate(found, 1):
        print(f"  {index}. {name} ({display_name(agents_root() / name)})", file=sys.stderr)
    while True:
        print("Choose a number (q cancels; the-harness agent use ID remembers one): ", end="", file=sys.stderr, flush=True)
        try:
            answer = input().strip()
        except EOFError:
            answer = "q"
        if answer.lower() == "q":
            raise IdentityError("no identity chosen")
        if answer.isdigit() and 1 <= int(answer) <= len(found):
            return found[int(answer) - 1]
        if answer in found:
            return answer


def persona_text(file: Path) -> str | None:
    """What somebody wrote in a persona file of an earlier version, without the heading and the comments it was created with. None if that is
    nothing."""
    if not file.is_file():
        return None
    text = re.sub(r"<!--.*?-->", "", file.read_text(encoding="utf-8", errors="replace"), flags=re.S).strip()
    return re.sub(r"\A# (?:Soul|User)[ \t]*(?:\n|\Z)", "", text).strip() or None


def display_name(directory: Path) -> str:
    path = Path(directory) / "IDENTITY.md"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            found = re.match(r"\s*[-*]\s*(?:\*\*)?Name:?(?:\*\*)?:?\s*(.+?)\s*$", line, re.I)
            if found:
                return found.group(1)
    return Path(directory).name


def checked_name(name) -> str:
    """A display name as it is kept, or a ValueError: one line, as `display_name` reads lines, of 1-200 characters."""
    name = str(name or "").strip()
    if not name or len(name) > 200 or name.splitlines() != [name]:
        raise ValueError("a display name is one line of 1-200 characters")
    return name


def identity_md(name, avatar=None):
    return ("# Identity\n\n<!-- Your agent's name and look. The id stays the same when the name changes. -->\n\n"
            f"- Name: {name}\n" + (f"- Avatar: {avatar}\n" if avatar else ""))


class Identity:
    """One identity's folder (created on first opening unless `create` is false; migrated
    from an earlier version's layout). One that is created has its world at `work_directory`, if that is given (`usable_work_directory`)."""

    def __init__(self, name="default", *, root=None, create=True, work_directory: Path | None = None):
        self.id = identifier(name)
        self.root = agents_root(root)
        self.directory = self.root / self.id
        if not (self.directory / "identity.json").is_file() and not create:
            raise IdentityError(f"no identity {self.id!r}: the-harness agent new {self.id}")
        self.directory.mkdir(parents=True, exist_ok=True)
        with file_lock(self.directory / ".identity.lock"):
            path = self.directory / "identity.json"
            if not path.exists():
                self._create(work_directory)
            self.config = read(path, {})
            if self.config.get("schema") != 1 or self.config.get("id") != self.id:
                raise ValueError("identity schema or ID mismatch")
            if self.config.get("format") != FORMAT:  # of an earlier version, which had no key
                self._write_new_files()
        self._ws_usage_cache: tuple[str, float, int] | None = None

    # Creation.

    def _create(self, work_directory: Path | None):
        # schema 1 stays so that an earlier version opens it; format says what this one reads.
        save(self.directory / "identity.json", {"schema": 1, "id": self.id, "created": time.time()} | (
            {"world": str(work_directory)} if work_directory is not None else {}))
        self.world_storage.mkdir(parents=True, exist_ok=True)  # from now on a world elsewhere without it is one that is gone
        self._write_new_files()

    def _write_new_files(self):
        if not (self.directory / "IDENTITY.md").exists():
            atomic_write(self.directory / "IDENTITY.md", identity_md(self.id))
        (self.directory / "sessions").mkdir(exist_ok=True)
        key = self.root / ".keys" / f"{self.id}.json"
        if key.exists():
            public = base64.b64decode(read(key, {})["public_key"])
        else:
            seed, public = keys.generate()
            key.parent.mkdir(parents=True, exist_ok=True)
            save(key, {"type": "ed25519", "id": self.id, "seed": base64.b64encode(seed).decode(),
                       "public_key": base64.b64encode(public).decode()})
        config = read(self.directory / "identity.json", {})
        config.update({"format": FORMAT, "public_key": base64.b64encode(public).decode(),
                       "model": config.get("model")})
        save(self.directory / "identity.json", config)
        self.config = config
        if not (self.directory / "avatar_iris.json").is_file():
            self._ensure_avatar_iris()

    # Who it is.

    @property
    def name(self) -> str:
        return display_name(self.directory)

    def rename(self, name) -> None:
        """Change the display name only; the id stays."""
        name = checked_name(name)
        path = self.directory / "IDENTITY.md"
        text = path.read_text(encoding="utf-8") if path.exists() else identity_md(self.id)
        replaced, count = re.subn(r"(?mi)^(\s*[-*]\s*(?:\*\*)?Name:?(?:\*\*)?:?\s*).*$",
                                  lambda found: found.group(1) + name, text, count=1)
        atomic_write(path, replaced if count else text.rstrip("\n") + f"\n- Name: {name}\n")
        _tell_settings_listeners(self.directory)

    # What the memory of the Agent has at first.

    def begin_with(self, text) -> None:
        """The world of this identity, which has none yet, begins with this text as the first record in the memory of the Agent."""
        if text and str(text).strip():
            save(self.directory / BEGINNING, read(self.directory / BEGINNING, {}, recover=True) | {"text": str(text).replace("\r\n", "\n").strip()})

    def begin_anew(self, text, work_directory: Path | None = None) -> None:
        """The same for one whose world has nothing in it that anybody did: with nothing of what is there it begins once more, at `work_directory` if that is given
        (`usable_work_directory`). Its quota stays."""
        from harness_agent.memory import earlier_world

        earlier_world.upgrade(self)
        old = self.world_directory
        new = old if work_directory is None else work_directory
        if new != old:
            (new / STORAGE).mkdir(parents=True, exist_ok=True)
            if (quota := old / STORAGE / "model.json").is_file():
                shutil.copy2(quota, new / STORAGE)
            self.choose_world(new)
        for one in list(old.iterdir()) if old.is_dir() else ():
            if new != old and overlaps(one, new):
                continue
            if new == old and one.name == STORAGE:
                for kept in one.iterdir():
                    if kept.name != "model.json":
                        remove(kept)
            else:
                remove(one)
        if new != old and old == self._default_world():
            old.rmdir()
        for name in (ACCESSORIES, WORN_PICTURE):
            (self.directory / name).unlink(missing_ok=True)
        self.begin_with(text)

    def has_begun(self) -> bool:
        """Whether there is an Agent in a world: from then on what it is and what it wears is only changed there."""
        return (self.world_storage / "app.db").is_file() or self._copied() is not None

    def beginning(self) -> str | None:
        return read(self.directory / BEGINNING, {}, recover=True).get("text") or persona_text(self.directory / "SOUL.md")

    @property
    def public_key(self) -> bytes:
        return base64.b64decode(self.config["public_key"])

    @property
    def fingerprint(self) -> str:
        return keys.fingerprint(self.public_key)

    def sign(self, message: bytes) -> bytes:
        stored = read(self.root / ".keys" / f"{self.id}.json", None)
        if stored is None:
            raise IdentityError(f"the private key of {self.id} is not on this computer")
        return keys.sign(base64.b64decode(stored["seed"]), message)

    @property
    def avatar_preset(self) -> str:
        from harness_agent.identity.presets import default_avatar_for_id, normalize_avatar_preset

        if self._copied() is None:
            stored = normalize_avatar_preset(self.config.get("avatar_preset"))
        else:
            stored = next((found for one in reversed(self.accessories()) if isinstance(one.get("color"), str) and (found := normalize_avatar_preset(one["color"]))), None)
        return stored or default_avatar_for_id(self.id)

    @staticmethod
    def _load_avatar_kernel():
        from harness_avatar import assets as avatar_assets
        from harness_avatar import iris as avatar_iris
        return avatar_iris, avatar_assets

    @staticmethod
    def _png_has_recipe_chunk(png_bytes: bytes) -> bool:
        """Detect embedded `gbRC` recipe chunk written by `partner_studio.js` / `partner_recipe.js`."""
        from harness_agent.identity import look

        return look.recipe(png_bytes) is not None

    @staticmethod
    def _normalize_avatar_source(value) -> str:
        clean = str(value or "").strip().lower()
        if clean not in ("generated", "uploaded", "preset"):
            raise ValueError(
                f"avatar_source must be 'generated', 'uploaded', or 'preset' (got {value!r})"
            )
        return clean

    def _ed25519_seed_bytes(self) -> bytes:
        key_path = self.root / ".keys" / f"{self.id}.json"
        stored = read(key_path, None)
        if isinstance(stored, dict) and stored.get("seed"):
            return base64.b64decode(stored["seed"])
        iris_key_path = self.root / ".keys" / f"{self.id}.iris.json"
        stored_iris = read(iris_key_path, None)
        if isinstance(stored_iris, dict) and stored_iris.get("seed"):
            return base64.b64decode(stored_iris["seed"])
        seed, public = keys.generate()
        iris_key_path.parent.mkdir(parents=True, exist_ok=True)
        save(
            iris_key_path,
            {
                "type": "ed25519",
                "id": self.id,
                "seed": base64.b64encode(seed).decode(),
                "public_key": base64.b64encode(public).decode(),
            },
        )
        return seed

    def _infer_default_avatar_source(self) -> str:
        avatar_path = self.directory / "avatar.png"
        if avatar_path.is_file():
            try:
                raw_png = avatar_path.read_bytes()
            except OSError:
                raw_png = b""
            return "generated" if self._png_has_recipe_chunk(raw_png) else "uploaded"
        cfg = getattr(self, "config", None)
        if not isinstance(cfg, dict):
            cfg = read(self.directory / "identity.json", {})
        if cfg.get("avatar_preset"):
            return "preset"
        return "generated"

    def _write_avatar_iris_unlocked(self, skin, avatar_source: str) -> dict:
        payload = {
            "schema": "avatar-iris-store-v2",
            "identity_id": self.id,
            "pubkey_hex": skin.pubkey_hex,
            "avatar_source": avatar_source,
            "skin": skin.to_dict(),
            "updated_at": round(time.time(), 3),
        }
        target = self.directory / "avatar_iris.json"
        atomic_write(target, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return {"avatar_source": avatar_source, "iris_skin": payload["skin"]}

    def _ensure_avatar_iris(self) -> dict:
        avatar_iris, _ = self._load_avatar_kernel()
        lock_path = self.directory / ".avatar-iris.lock"
        target = self.directory / "avatar_iris.json"
        with file_lock(lock_path):
            raw = read(target, None) if target.is_file() else None
            earlier = raw.get("skin_mount_state") if isinstance(raw, dict) else None
            if isinstance(earlier, dict) and earlier.get("mounts"):  # an earlier version had what is worn here: the world begins with it now
                save(self.directory / BEGINNING, read(self.directory / BEGINNING, {}, recover=True) | {"mounts": earlier["mounts"]})
            if isinstance(raw, dict):
                try:
                    skin = avatar_iris.IrisSkin.from_dict(earlier["skin"] if isinstance(earlier, dict) else raw["skin"])
                    src = self._normalize_avatar_source(raw.get("avatar_source") or self._infer_default_avatar_source())
                    cfg = getattr(self, "config", None)
                    if not isinstance(cfg, dict):
                        cfg = read(self.directory / "identity.json", {})
                    expected_pub = self.public_key.hex() if cfg.get("public_key") else None
                    if avatar_iris.verify_iris_skin(skin) and expected_pub in (None, skin.pubkey_hex):
                        if isinstance(earlier, dict):
                            return self._write_avatar_iris_unlocked(skin, src)
                        return {"avatar_source": src, "iris_skin": skin.to_dict()}
                except (ValueError, TypeError, KeyError, OSError) as exc:
                    _log.debug("Re-initializing avatar_iris.json for %s: %s", self.id, exc)
            skin = avatar_iris.create_iris_skin(self._ed25519_seed_bytes())
            if not avatar_iris.verify_iris_skin(skin):
                raise ValueError("minted iris_skin failed Ed25519 verification")
            return self._write_avatar_iris_unlocked(skin, self._infer_default_avatar_source())

    def _first_avatar_source(self, avatar_source: str) -> None:
        """What the picture is that the world begins with."""
        current = self._ensure_avatar_iris()
        avatar_iris, _ = self._load_avatar_kernel()
        with file_lock(self.directory / ".avatar-iris.lock"):
            self._write_avatar_iris_unlocked(avatar_iris.IrisSkin.from_dict(current["iris_skin"]), self._normalize_avatar_source(avatar_source))

    # What it wears, its look among it. That is in its world; what is here is for when that is not open, and for a world that is to begin.

    def _copied(self) -> list[dict] | None:
        """What was worn in the world last, as `accessories` gives it; None if the world has not said it yet. An earlier version wrote only the accessories, as a list."""
        found = read(self.directory / ACCESSORIES, None, recover=True)
        return found.get("worn") if isinstance(found, dict) else None

    def accessories(self) -> list[dict]:
        """What the Agent wears, of each the `name` and the fields a picture is drawn by, as it was in the world last, or as it will be when that has begun. Of a `picture` it is the SHA-256
        that is among them (`worn_picture`)."""
        return found if (found := self._copied()) is not None else [_as_copied(one)[0] for one in self.worn_at_first()]

    def copy_accessories(self, worn: list[dict]) -> None:
        """Only the world calls this, when it has changed (`Life`).

        CHOICE, REPLACEABLE: that the copy is these files, and is compared with each change of the world."""
        found = [_as_copied({"name": one["name"], "content": one}) for one in worn]
        rows, pictures = [row for row, _ in found], [picture for _, picture in found if picture is not None]
        if rows != self._copied():
            if pictures:
                atomic_write(self.directory / WORN_PICTURE, pictures[-1])
            save(self.directory / ACCESSORIES, {"worn": rows})

    def worn_picture(self) -> bytes | None:
        """The picture that is shown for the Agent: the last that it wears."""
        if (worn := self._copied()) is None:
            return next((one["content"]["picture"] for one in reversed(self.worn_at_first()) if "picture" in one["content"]), None)
        if not any("picture" in one for one in worn):
            return None
        try:
            return (self.directory / WORN_PICTURE).read_bytes()
        except OSError:
            return None

    def worn_at_first(self) -> list[dict]:
        """What the Agent wears when its world begins, or gets objects for that, each `{"name", "content"}`: what it wore in a world that was lost, else what its picture was drawn with, or the
        look it has without one."""
        if (last := self._copied()) is not None:
            picture = self.worn_picture()
            return [{"name": one["name"], "content": {name: value for name, value in one.items() if name not in ("name", "picture")} | ({"picture": picture} if "picture" in one and picture else {})}
                    for one in last]
        worn = self._look_at_first()
        if isinstance(last := read(self.directory / ACCESSORIES, None, recover=True), list):  # an earlier version had only these in the world
            return [{"name": one["name"], "content": {name: value for name, value in one.items() if name != "name"}} for one in last] + _no_accessories(worn)
        names = {one["name"] for one in worn}
        for one in self._mounts_at_first():
            name = str(one["asset"].get("asset_id") or "asset")
            while name in names:
                name += "-2"
            names.add(name)
            worn.append({"name": name, "content": {"title": name, "asset": one["asset"], "mount": one["mount"]}})
        return worn

    def worn_so_far(self, brought: int) -> list[dict]:
        """The same for a world with an Agent of an earlier version (`harness_agent.agent.initial.BROUGHT`): what it wore for which that has no objects."""
        return _no_accessories(self._look_at_first()) if brought == 3 else self.worn_at_first()

    def _look_at_first(self) -> list[dict]:
        """What its picture was drawn with, or what its id gives it. A picture that was not drawn here is worn itself, over that, and so is a color that was chosen."""
        from harness_agent.identity import look
        from harness_agent.identity.presets import normalize_avatar_preset

        source, picture = self._ensure_avatar_iris()["avatar_source"], self._png()
        worn = None if picture is None or source == "uploaded" else look.worn_in(look.recipe(picture) or {})
        if worn is not None:
            return worn
        worn = look.born_with(self.id)
        if picture is not None:
            worn.append(picture_to_wear(picture))
        elif color := normalize_avatar_preset(self.config.get("avatar_preset")):
            worn.append(color_to_wear(color))
        return worn

    def _png(self) -> bytes | None:
        try:
            return (self.directory / "avatar.png").read_bytes()
        except OSError:
            return None

    def _mounts_at_first(self) -> list[dict]:
        self._ensure_avatar_iris()  # an earlier version had them there
        return read(self.directory / BEGINNING, {}, recover=True).get("mounts", [])

    def _drawn_mounts(self, skin: dict, worn: list[dict]) -> list[dict]:
        """Of these the shapes that can be drawn: signed, and of this agent."""
        _, avatar_assets = self._load_avatar_kernel()
        found = []
        for one in worn:
            if "asset" in one and "mount" in one:
                try:
                    found = avatar_assets.SkinMountState.from_dict({"schema": avatar_assets.MOUNT_STATE_SCHEMA, "skin": skin, "mounts": [
                        *found, {"asset": one["asset"], "mount": one["mount"]}]}).to_dict()["mounts"]
                except (ValueError, TypeError, KeyError):
                    continue
        return found

    # What a picture is before the world begins. After that it is given to the Agent (`harness_agent.host.avatar`).

    def set_avatar_preset(
        self,
        preset: str,
        *,
        clear_custom: bool = False,
        avatar_source: str | None = None,
    ) -> str:
        from harness_agent.identity.presets import normalize_avatar_preset

        chosen = normalize_avatar_preset(preset)
        if not chosen:
            raise IdentityError(f"unknown avatar preset or hex color {preset!r}")
        self.config = read(self.directory / "identity.json", self.config) | {"avatar_preset": chosen}
        save(self.directory / "identity.json", self.config)
        if clear_custom:
            (self.directory / "avatar.png").unlink(missing_ok=True)
            self._first_avatar_source(avatar_source=avatar_source or "preset")
        elif avatar_source is not None:
            self._first_avatar_source(avatar_source=avatar_source)
        elif not (self.directory / "avatar.png").is_file():
            self._first_avatar_source(avatar_source="preset")
        return chosen

    def save_avatar_png(self, png_bytes: bytes, *, avatar_source: str | None = None) -> Path:
        """Persist a validated PNG avatar at `agents/<id>/avatar.png` (<= 2 MB). It is what the world begins with, and the picture of a card. What the Agent of a world wears does not change by it."""
        if not isinstance(png_bytes, (bytes, bytearray)) or len(png_bytes) < 24:
            raise IdentityError("avatar image must be a valid PNG")
        if len(png_bytes) > 2 * 1024 * 1024:
            raise IdentityError("avatar image exceeds 2 MB limit")
        raw_png = bytes(png_bytes)
        if not raw_png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise IdentityError("avatar image must be a PNG file")
        eff_source = (
            self._normalize_avatar_source(avatar_source)
            if avatar_source is not None
            else ("generated" if self._png_has_recipe_chunk(raw_png) else "uploaded")
        )
        target = self.directory / "avatar.png"
        atomic_write(target, raw_png)
        self._first_avatar_source(avatar_source=eff_source)
        return target

    def clear_avatar(self) -> None:
        (self.directory / "avatar.png").unlink(missing_ok=True)
        fallback_source = "preset" if self.config.get("avatar_preset") else "generated"
        self._first_avatar_source(avatar_source=fallback_source)

    def avatar_info(self) -> dict:
        """What it is drawn from: all that it wears. With a `picture` among that, its SHA-256, that is shown."""
        skin, worn = self._ensure_avatar_iris()["iris_skin"], self.accessories()
        picture = next((one["picture"] for one in reversed(worn) if "picture" in one), None)
        return {
            "avatar_preset": self.avatar_preset,
            "has_avatar": picture is not None,
            "picture": picture,
            "avatar_source": "uploaded" if picture is not None else "preset" if any("color" in one for one in worn) else "generated",
            "iris_skin": skin,
            "iris_mounts": self._drawn_mounts(skin, worn),
            "accessories": worn,
        }

    # Memory: memory/<entry>.md (active), memory/archive/<entry>.md (cold), MEMORY.md its index.

    # Conversations.

    # Settings that apply per identity, and its spending.

    def settings(self) -> dict:
        """The agent.* settings for this identity: its own values over the global ones."""
        from harness.sdk import Settings, check_setting

        values = dict(Settings(data()).get().get("agent") or {})
        own = self._own_settings().get("agent") or {}
        for key, value in own.items():
            try:
                values[key] = check_setting("agent", key, value)
            except (ValueError, KeyError):
                pass  # a value that no longer checks: the global one
        return values

    def _own_settings(self) -> dict:
        path = self.directory / "settings.toml"
        try:
            return tomllib.loads(atomic_read_text(path))
        except FileNotFoundError:
            return {}

    def set_setting(self, key, value, section_name="agent") -> dict:
        """This identity's own value of <section>.<key> (None: the global one again). Only a
        setting whose scope is identity has one; a ValueError says so for any other."""
        from harness.sdk import check_setting, settings_schema

        if section_name == "ghost":
            section_name = "agent"
        spec = (settings_schema.get(section_name) or {}).get(key)
        if spec is None:
            raise ValueError(f"no setting {section_name}.{key}")
        if spec.scope != "identity":
            raise ValueError(f"{section_name}.{key} is one setting for this computer, not an identity's: "
                             f"the-harness config set {section_name}.{key} VALUE without --identity")
        checked = None if value is None else check_setting(section_name, key, value)
        self._write_setting(key, checked, section_name)
        return self.settings()

    def _write_setting(self, key, value, section_name="agent") -> None:
        from harness.sdk import toml_dumps

        own = self._own_settings()
        section = own.setdefault(section_name, {})
        if value is None:
            section.pop(key, None)
        else:
            section[key] = value
        if not section:
            own.pop(section_name, None)
        atomic_write(self.directory / "settings.toml", toml_dumps(own))
        _tell_settings_listeners(self.directory)

    def own(self) -> dict:
        """The settings this identity has a value of its own for: {"section.key": value}."""
        from harness.sdk import settings_schema

        found = {}
        for section, values in self._own_settings().items():
            for key, value in (values.items() if isinstance(values, dict) else ()):
                spec = (settings_schema.get(section) or {}).get(key)
                if spec is not None and spec.scope == "identity":
                    found[f"{section}.{key}"] = value
        return found

    def effective(self) -> dict:
        """Every setting an identity may have its own value of, as it holds for this one:
        {"section.key": its own value, else the global one}."""
        from harness.sdk import Settings, settings_schema

        values = Settings(data()).get()
        own = self.own()
        return {f"{section}.{key}": own.get(f"{section}.{key}", (values.get(section) or {}).get(key, spec.default))
                for section, keys in settings_schema.items() for key, spec in keys.items() if spec.scope == "identity"}

    def model_entry(self):
        """The model list's entry this identity uses (agent.model: its own, else the global
        one, else what an earlier version kept), or None for the default model."""
        return self.effective().get("agent.model") or self.config.get("model") or None

    def model_effort(self) -> str | None:
        """This identity's own reasoning effort override (agent.reasoning_effort), or None
        when empty/unset (meaning follow global default)."""
        raw = str(self.effective().get("agent.reasoning_effort") or "").strip()
        return raw or None

    def wakes_at_once(self) -> int:
        """How many external agents execute at once as the model of this identity (agent.wakes_at_once)."""
        return int(self.effective().get("agent.wakes_at_once"))

    def model_options(self) -> dict[str, str]:
        """This identity's own default model options (agent.model_options)."""
        raw = self.effective().get("agent.model_options")
        if not isinstance(raw, dict):
            return {}
        return {
            str(k).strip(): str(v).strip()
            for k, v in raw.items()
            if str(k).strip() and v is not None and str(v).strip() not in ("", "default")
        }

    # Where its world is. That is one directory, the work directory of the Agent: its files are there, and what the world keeps besides is in `STORAGE` there.

    @property
    def world_directory(self) -> Path:
        return self._world_places()[0]

    @property
    def world_storage(self) -> Path:
        return self._world_places()[1]

    def _world_places(self) -> tuple[Path, Path]:
        from harness_agent.memory import earlier_world

        if (earlier := earlier_world.places(self)) is not None:
            return earlier
        directory = self.chosen_world() or self._default_world()
        return directory, directory / STORAGE

    def _default_world(self) -> Path:
        return (self.directory / "world").resolve()

    def chosen_world(self) -> Path | None:
        """The directory that whoever created this identity chose for its world, there or not; None if it is the default one.
        CHOICE, REPLACEABLE: that it can be chosen, and that it is written down in `identity.json`."""
        chosen = read(self.directory / "identity.json", {}).get("world")
        return Path(chosen) if chosen else None

    def choose_world(self, directory: Path) -> None:
        """Write down where the world is, which has not begun."""
        self.config = read(self.directory / "identity.json", {}) | {"world": str(directory)}
        save(self.directory / "identity.json", self.config)
        self.invalidate_workspace_usage()

    def world_is_there(self) -> bool:
        """False if the world is in a directory that was chosen, and that is gone, as with its disk."""
        return (chosen := self.chosen_world()) is None or has_storage(chosen)

    def world_not_there(self) -> WorkspaceError:
        return WorkspaceError(f"the work directory {self.world_directory} is not there", "put it back or connect its disk, then: the-harness host restart")

    def world_to_open(self) -> Path:
        """The directory of the world, for it to be opened. A WorkspaceError if it is gone: no other is begun in its place."""
        if not self.world_is_there():
            raise self.world_not_there()
        directory, storage = self._world_places()
        storage.mkdir(parents=True, exist_ok=True)
        if not (ignored := storage / ".gitignore").is_file():  # a repository of the Agent in this directory has its files, and not the storage
            ignored.write_text("*\n", encoding="utf-8")
        return directory

    def invalidate_workspace_usage(self) -> None:
        self._ws_usage_cache = None

    @staticmethod
    def _scan_workspace_bytes(ws: Path) -> int:
        if not ws.is_dir():
            return 0
        total, stack = 0, [ws]
        while stack:
            cur = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        try:
                            if entry.is_symlink() or cur == ws and is_storage(entry.name):
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.is_file(follow_symlinks=False):
                                total += int(entry.stat(follow_symlinks=False).st_size)
                        except OSError:
                            continue
            except OSError:
                continue
        return total

    def workspace_usage_bytes(self, *, force: bool = False, cache: bool = True) -> int:
        """Recursive byte count of the files in `world_directory` (skipping symlinks and the storage of the world; 30s TTL with
        non-blocking stale-while-revalidate refresh once primed)."""
        ws = self.world_directory
        if not cache:
            return self._scan_workspace_bytes(ws)
        key = str(ws)
        now = time.monotonic()
        cached = getattr(self, "_ws_usage_cache", None)
        if not force and cached is not None and cached[0] == key:
            if (now - cached[1]) < 30.0:
                return cached[2]
            if not getattr(self, "_ws_usage_refreshing", False):
                import threading

                self._ws_usage_refreshing = True

                def _refresh() -> None:
                    try:
                        total = self._scan_workspace_bytes(ws)
                        self._ws_usage_cache = (key, time.monotonic(), total)
                    finally:
                        self._ws_usage_refreshing = False

                threading.Thread(target=_refresh, name=f"ws-usage-{self.id}", daemon=True).start()
            return cached[2]
        total = self._scan_workspace_bytes(ws)
        self._ws_usage_cache = (key, now, total)
        return total

    def workspace_snapshot(self, *, force: bool = False, cache: bool = True) -> dict:
        """Where the work directory is, and how much is in it."""
        used = self.workspace_usage_bytes(force=force, cache=cache)
        return {"path": str(self.world_directory), "used_bytes": used, "used_mb": round(used / (1024 * 1024), 2)}

    def allows(self, capability: str) -> bool:
        """Whether its agent may search the web ("web_search") or open pages ("browser"): access.capabilities."""
        given = self.effective().get("access.capabilities")
        return not isinstance(given, dict) or given.get(capability, True) is not False

    def account(self):
        """Its spending account: what its model calls really cost."""
        from harness.sdk import spending

        return spending.Account(self.directory / "usage")

    def take_earlier_daily_limit(self) -> float:
        """The dollars a day that earlier versions let its model calls cost (0: no limit), for the quota of its
        world to begin with (world/model.py). That limit and those kept beside it leave its settings."""
        from harness.sdk import Settings, toml_dumps

        own = self._own_settings()
        section = own.get("agent") or {}
        value = section.get("daily_budget")
        if value is None and (self.directory / "usage" / "limits.json").is_file():
            # It ran under the limit this computer sets for every identity.
            value = Settings(data()).remembered("agent", "daily_budget")
        earlier = [section.pop(key) for key in ("daily_budget", "daily_calls", "reserve") if key in section]
        if earlier:
            if not section:
                own.pop("agent", None)
            atomic_write(self.directory / "settings.toml", toml_dumps(own))
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0.0

    # Its life: one host at a time.

    def live(self) -> dict:
        """Claim this identity's life for this process (kept until it ends): the holder of
        .life.lock, or a process of the holder's data directory attaching to it. Refused
        (IdentityError) while a process of another data directory holds it, and once it was
        retired here (it has moved)."""
        check_here(self.directory)
        return _claim(self)

    def _last_active(self) -> float:
        """Fast mtime estimate of when this identity last had activity (for switcher ordering)."""
        best = 0.0
        for rel in ("sessions", "usage", "identity.json"):
            target = self.directory / rel
            try:
                if target.is_dir():
                    best = max(best, target.stat().st_mtime)
                    for child in target.iterdir():
                        try:
                            best = max(best, child.stat().st_mtime)
                        except OSError:
                            continue
                elif target.is_file():
                    best = max(best, target.stat().st_mtime)
            except OSError:
                continue
        return best

    def _today_cost_usd(self) -> float:
        from harness.sdk import spending

        try:
            calls = spending.Account(self.directory / "usage").calls()
            return round(sum(float(row.get("cost_usd") or 0.0) for row in calls), 6)
        except Exception:
            return 0.0

    def _model_name(self, entry_id: str) -> str:
        from harness.sdk import model_list

        if not entry_id:
            return ""
        try:
            return model_list.display_name(data(), entry_id)
        except Exception:
            return "" if model_list.is_entry_id(entry_id) else str(entry_id)

    def model_provider(self, entry_id: str | None = None) -> str:
        """Resolve this identity's effective model provider (own model, else global default)."""
        from harness.sdk import model_list

        ident = self.model_entry() if entry_id is None else entry_id
        try:
            return model_list.provider_of(data(), ident)
        except Exception:
            return ""

    def budget_available(self, entry_id: str | None = None) -> bool:
        """Whether this identity's active model is paid for in dollars (an external agent runs under
        its user's own plan)."""
        from harness.sdk import providers

        return not providers.is_agent(self.model_provider(entry_id))

    def to_dict(self, *, verbose=False) -> dict:
        from harness.sdk import providers

        row = {"id": self.id, "name": self.name, "folder": str(self.directory),
               **({"moved": True} if (self.directory / RETIRED).exists() else {})}
        try:
            row["model"] = self.model_entry() or ""
            row["effort"] = self.model_effort() or ""
            row["model_options"] = self.model_options() or None
        except Exception:
            row.setdefault("model", self.config.get("model") or "")
            row.setdefault("effort", "")
            row.setdefault("model_options", None)
        model_id = row.get("model") or ""
        provider = self.model_provider(model_id)
        budget_ok = not providers.is_agent(provider)
        row["model_name"] = self._model_name(model_id)
        row["model_provider"] = provider
        row["budget_available"] = budget_ok
        row["today_cost_usd"] = self._today_cost_usd() if budget_ok else None
        row["last_active"] = self._last_active()
        row.update(self.avatar_info())
        if verbose:
            row["fingerprint"] = self.fingerprint
        return row


# The lives this process holds: {identity folder: the entered file lock}.
_LIVES = {}


def _claim(identity) -> dict:
    import os
    from harness.sdk import pid_alive

    key = str(identity.directory)
    life = identity.directory / "life.json"
    here = {"pid": os.getpid(), "data": str(data()), "started": time.time()}
    if key in _LIVES:
        return {"holder": here, "attached": False}
    lock = file_lock(identity.directory / ".life.lock", blocking=False)
    try:
        lock.__enter__()
    except BlockingIOError:
        holder = read(life, {})
        if holder.get("data") == here["data"]:
            return {"holder": holder, "attached": True}
        alive = pid_alive(holder.get("pid"))
        raise IdentityError(
            f"identity {identity.id} is alive in another host (process {holder.get('pid')}"
            f"{'' if alive else ', not answering'}, data directory {holder.get('data')}); one identity lives in one "
            "host at a time: stop that one first") from None
    if not _LIVES:
        import atexit
        atexit.register(_release_all)
    _LIVES[key] = lock
    save(life, here)
    return {"holder": here, "attached": False}


def _release_all():
    for key in list(_LIVES):
        _LIVES.pop(key).__exit__(None, None, None)


def release(identity) -> None:
    """Let go of a life this process holds."""
    lock = _LIVES.pop(str(identity.directory), None)
    if lock is not None:
        lock.__exit__(None, None, None)


def picture_to_wear(png: bytes) -> dict:
    """What is given to an Agent with a picture, `{"name", "content"}`. CHOICE, REPLACEABLE: that a picture, and a color, is part of the Agent like all else that it wears."""
    return {"name": "picture", "content": {"title": "Picture", "picture": png}}


def color_to_wear(color: str) -> dict:
    return {"name": "color", "content": {"title": "Color", "color": color}}


def _no_accessories(worn: list[dict]) -> list[dict]:
    return [one for one in worn if "decor" not in one["content"]]


def _as_copied(one: dict) -> tuple[dict, bytes | None]:
    """What a frontend is told of what is worn, `{"name", "content"}`, and the picture that it is, if it is one. What is in an object can be anything."""
    from harness_agent.agent.accessories import shown
    from harness_agent.world.programs import sizes_for_bytes

    row, picture = shown(one["content"]), None
    if isinstance(row.get("picture"), bytes) and row["picture"].startswith(b"\x89PNG\r\n\x1a\n"):
        picture = row["picture"]
        row["picture"] = hashlib.sha256(picture).hexdigest()
    else:
        row.pop("picture", None)
    return {"name": one["name"]} | sizes_for_bytes(row), picture


def create(name, *, display=None, root=None, settings=None, text=None, avatar_preset=None, avatar_bytes=None, avatar_source=None, work_directory=None) -> Identity:
    """A new identity `name`, with a display name, settings of its own and an avatar if they are given. Its world begins with the `text` as the
    first record in the memory of the Agent, which wears what the picture was drawn with. The world is at `work_directory`, a path, if that is given, and stays there."""
    from harness.sdk import check_setting, settings_schema
    from harness_agent.identity.presets import normalize_avatar_preset

    identifier(name)
    if display:
        checked_name(display)
    if name in identities(root):
        raise IdentityError(f"identity {name!r} exists already")
    # A folder of a file system that ignores case is the folder of both spellings, and an identity moves between computers.
    if (same := next((one for one in identities(root) if one.casefold() == name.casefold()), None)) is not None:
        raise IdentityError(f"identity {same!r} exists already, and {name!r} differs from it only in case")
    # What was there before this call is not this call's to remove when it fails.
    directory, key = agents_root(root) / name, agents_root(root) / ".keys" / f"{name}.json"
    had, had_key = {one.name for one in directory.iterdir()} if directory.is_dir() else None, key.exists()
    norm_avatar = None
    if avatar_preset is not None and str(avatar_preset).strip():
        norm_avatar = normalize_avatar_preset(str(avatar_preset).strip())
        if not norm_avatar:
            raise IdentityError(f"unknown avatar preset or hex color {avatar_preset!r}")
    if avatar_bytes is not None:
        if not isinstance(avatar_bytes, (bytes, bytearray)) or not bytes(avatar_bytes).startswith(b"\x89PNG\r\n\x1a\n"):
            raise IdentityError("avatar image must be a PNG file")
        if len(avatar_bytes) > 2 * 1024 * 1024:
            raise IdentityError("avatar image exceeds 2 MB limit")
    # Validate all initial settings upfront before touching disk so failures leave no partial state.
    checked_settings = []
    if isinstance(settings, dict):
        for full_key, raw_value in settings.items():
            if raw_value is None or raw_value == "":
                continue
            section_name, dot, key = str(full_key).partition(".")
            if not dot:
                section_name, key = "agent", section_name
            spec = (settings_schema.get(section_name) or {}).get(key)
            if spec is None:
                raise IdentityError(f"no setting {section_name}.{key}")
            if spec.scope != "identity":
                raise IdentityError(f"{section_name}.{key} is a global setting, not an identity setting")
            try:
                checked_value = check_setting(section_name, key, raw_value)
            except ValueError as error:
                raise IdentityError(str(error)) from None
            checked_settings.append((section_name, key, checked_value))
    chosen = None if not str(work_directory or "").strip() else usable_work_directory(work_directory, root)
    new = [] if chosen is None else [one for one in (chosen, *chosen.parents) if not one.exists()]
    try:
        identity = Identity(name, root=root, work_directory=chosen)
        identity.begin_with(text)
        if norm_avatar is not None:
            identity.set_avatar_preset(norm_avatar, avatar_source=avatar_source if avatar_bytes is None else None)
        if avatar_bytes is not None:
            identity.save_avatar_png(bytes(avatar_bytes), avatar_source=avatar_source)
        elif avatar_source is not None:
            identity._first_avatar_source(avatar_source)
        if display:
            identity.rename(display)
        for section_name, key, checked_value in checked_settings:
            identity.set_setting(key, checked_value, section_name=section_name)
    except Exception:
        if had is None:
            rmtree_force(directory, ignore_errors=True)
        else:
            for one in directory.iterdir():
                if one.name not in had:
                    rmtree_force(one, ignore_errors=True) if one.is_dir() and not one.is_symlink() else one.unlink(missing_ok=True)
        if not had_key:
            key.unlink(missing_ok=True)
        if chosen is not None:
            rmtree_force(chosen / STORAGE, ignore_errors=True)
            for one in new:
                if one.is_dir():
                    one.rmdir()
        raise
    return identity


def remove(path: Path) -> None:
    """Remove a file or a directory. Of a link only the link."""
    if path.is_dir() and not path.is_symlink() and not is_junction(path):
        rmtree_force(path)
        return
    try:
        path.unlink()
    except PermissionError:  # Windows removes no read-only file, and no link to a directory this way
        if path.is_dir():
            path.rmdir()
        else:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            path.unlink()


def is_junction(path: Path) -> bool:
    return getattr(os.lstat(path), "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)


def rmtree_force(path: Path | str, *, ignore_errors: bool = False) -> None:
    """Remove a directory tree even when it contains read-only files (such as Git
    `.git/objects/` packfiles and `commit-graph` created on Windows)."""
    target = Path(path)
    if not target.exists():
        return
    def _make_writable(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
        try:
            parent = os.path.dirname(p)
            if parent:
                os.chmod(parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
        try:
            func(p)
        except OSError:
            if not ignore_errors:
                raise

    kwargs = {"onexc": _make_writable} if sys.version_info >= (3, 12) else {"onerror": _make_writable}
    for attempt in range(6):
        try:
            shutil.rmtree(target, **kwargs)
            return
        except OSError as exc:
            winerr = getattr(exc, "winerror", None)
            if attempt < 5 and winerr in (5, 32, 145):
                time.sleep(0.15 * (attempt + 1))
                continue
            if not ignore_errors:
                raise
            return


def delete(name, *, root=None) -> None:
    """Remove identity `name`, its world and its private key; delegates to a running local session host
    of the same data directory to close its live `Life` first, or refuses while it is alive
    in another host/process. The caller lists what goes and asks first. CHOICE, REPLACEABLE: in a directory that was chosen for the world the files
    of the Agent stay."""
    identity = Identity(name, root=root, create=False)
    claim = identity.live()
    if claim.get("attached"):
        if root is None:
            from harness.sdk import Host

            try:
                host = Host.connect(start=False)
            except Exception:
                host = None
            if host is not None:
                host.post("/api/agent/identities", {"action": "delete", "id": name})
                return
        holder = claim.get("holder") or {}
        raise IdentityError(
            f"identity {identity.id} is alive in process {holder.get('pid')}; "
            "stop it before deleting")
    release(identity)
    if (chosen := identity.chosen_world()) is not None and chosen.is_dir():
        for one in list(chosen.iterdir()):
            if is_storage(one.name):
                remove(one)
    rmtree_force(identity.directory)
    (identity.root / ".keys" / f"{name}.json").unlink(missing_ok=True)
    if (identity.root / ".current").is_file() and \
            (identity.root / ".current").read_text(encoding="utf-8").strip() == name:
        (identity.root / ".current").unlink()
