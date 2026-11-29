"""The places an identity is connected to: its environments, each a chat of its own.

places.json in the identity folder lists them:

    {"id": "room", "kind": "space", "title": "The shared room", "address": "ws://..."}
    {"id": "chat-2", "kind": "space", "title": "Example chat", "channel": "chat",
     "serve": ["chat", "--config", "channels/chat-2.json"], "values": {"dm": "pairing"},
     "secrets": {"CHAT_TOKEN": "HARNESS_CHANNEL_CHAT_2_TOKEN"}}
    {"id": "project", "kind": "folder", "title": "project · the-harness", "folder": "/path",
     "check": "python -m pytest -q"}
    {"id": "browser", "kind": "browser", "title": "browser"}
    {"id": "desktop", "kind": "desktop", "title": "desktop"}

A space is entered through the Agent Space Protocol at its address (a space a package
serves, `serve`, is started by the life and entered at the address it prints); what it
pushes reaches the life as events. A chat channel's account is such a space (`channel`: its
kind, channels.py): `values` are its settings, and `secrets` names the credentials it is
given in its environment ({variable: the name it is kept under}), never kept here. A folder is watched: a change of its files is an event,
and the check it declares (its CI, run on a change) ends with an outcome like any action,
done or failed. Work in a folder, a browser or on the desktop goes through the task engine
(Host.task) with that environment. The desktop has one body: one chat uses it at a time.

Every place has `proactive` (spaces.<id>.proactive): off, learn or do; by default do for
folders and browsers, learn for the desktop, off for chat spaces.

A chat the owner starts can be given one of these places to work in (Life.work_in), as a
session of Claude Code or Codex is opened on a project: its work is then done there. For a
project folder that is a git repository it can be an isolated copy instead (copy): a git
worktree on a branch of the chat's own, so that nothing changes in the project itself until
that branch is merged."""
import fnmatch
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from .state import identifier, read, save

KINDS = ("space", "folder", "ssh", "browser", "desktop")
# Environments with one body: one chat at a time.
SINGLE_BODY = ("desktop",)
PROACTIVE = ("off", "learn", "do")
DEFAULT_PROACTIVE = {"folder": "learn", "ssh": "learn", "browser": "learn", "desktop": "learn", "space": "off"}
# A folder's files are looked at this often; a change is told once nothing changed for QUIET.
LOOK_SECONDS, QUIET_SECONDS = 3.0, 2.0
IGNORED = (".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", ".harness")


def load(identity) -> list:
    return [dict(row) for row in read(identity.directory / "places.json", [])]


def store(identity, rows) -> None:
    save(identity.directory / "places.json", rows)


def add(identity, kind, *, id=None, title=None, **fields) -> dict:
    """Connect a place (harness agent connect, Settings › Computer and Connectors)."""
    if kind not in KINDS:
        raise ValueError(f"a place is one of {', '.join(KINDS)}")
    rows = load(identity)
    place = identifier(id or kind)
    if any(row["id"] == place for row in rows):
        raise ValueError(f"place {place!r} is connected already")
    if kind == "folder":
        folder = Path(fields.get("folder") or "").expanduser()
        if not folder.is_dir():
            raise ValueError("a folder place needs an existing folder")
        fields["folder"] = str(folder.resolve())
    if kind == "ssh":
        from harness.sdk import ssh as harness_ssh

        spec = harness_ssh.normalize_spec(
            fields.get("host") or fields.get("target") or "",
            user=fields.get("user"),
            port=fields.get("port"),
            folder=fields.get("folder") or fields.get("path") or "~",
            target=fields.get("target"),
        )
        fields = {k: v for k, v in fields.items() if k not in ("host", "user", "port", "folder", "path", "target")}
        fields.update(spec)
    if kind == "space" and not (fields.get("address") or fields.get("serve")):
        raise ValueError("a space place needs its address (or what serves it)")
    ssh_leaf = ""
    if kind == "ssh":
        raw_f = str(fields.get("folder") or "~").replace("\\", "/").rstrip("/")
        ssh_leaf = raw_f.rsplit("/", 1)[-1] if raw_f and raw_f != "~" else "~"
    default_title = (
        f"{kind} · {Path(fields['folder']).name}" if kind == "folder"
        else f"{ssh_leaf} @ {fields['target']}" if kind == "ssh"
        else place
    )
    row = {"id": place, "kind": kind, "title": title or default_title, **fields}
    rows.append(row)
    store(identity, rows)
    return row


def remove(identity, place) -> None:
    store(identity, [row for row in load(identity) if row["id"] != place])


def project_id(rows, folder: Path) -> str:
    """An id for the place of the project `folder`: its name, as an id, with a number after it
    when another place has that one."""
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", folder.name).strip("-")[:48] or "project"
    if not name[0].isalnum():
        name = "p" + name
    taken, at, wanted = {row["id"] for row in rows}, 2, name
    while wanted in taken:
        wanted, at = f"{name}-{at}", at + 1
    return wanted


def ssh_project_id(rows, host: str, remote_path: str) -> str:
    leaf = remote_path.rstrip("/").split("/")[-1] if remote_path and remote_path != "~" else ""
    raw = f"ssh-{host}" + (f"-{leaf}" if leaf and leaf != "~" else "")
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-")[:48] or "ssh-project"
    if not name[0].isalnum():
        name = "s" + name
    taken, at, wanted = {row["id"] for row in rows}, 2, name
    while wanted in taken:
        wanted, at = f"{name}-{at}", at + 1
    return wanted


def ssh_config_hosts(config_path: Path | None = None) -> list[dict]:
    """Parse standard ~/.ssh/config Host aliases (including recursive Include) for quick SSH setup."""
    from harness.sdk import ssh as harness_ssh

    return harness_ssh.parse_ssh_config(config_path)


def _git(folder, *words) -> subprocess.CompletedProcess:
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(["git", "-C", str(folder), *words], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, stdin=subprocess.DEVNULL, **flags)


def repository(folder) -> Path | None:
    """The root of the git repository `folder` is in, or None."""
    try:
        found = _git(folder, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(found.stdout.strip()) if found.returncode == 0 and found.stdout.strip() else None


def git_workspace_info(folder) -> dict:
    """Inspect a local git repository: current branch, local branches, and registered worktrees."""
    root = repository(folder)
    if root is None:
        return {"git": False, "root": "", "current_branch": "", "branches": [], "worktrees": []}
    cur = _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if cur == "HEAD":
        cur = ""
    raw_branches = _git(root, "for-each-ref", "--sort=-committerdate", "--format=%(refname:short)", "refs/heads").stdout.splitlines()
    branches = [b.strip() for b in raw_branches if b.strip()][:60]
    if cur and cur not in branches:
        branches.insert(0, cur)
    worktrees: list[dict] = []
    wt_out = _git(root, "worktree", "list", "--porcelain")
    if wt_out.returncode == 0:
        entry: dict = {}
        for line in [*wt_out.stdout.splitlines(), ""]:
            if not line.strip():
                if entry.get("path") and not entry.get("bare"):
                    p = Path(entry["path"])
                    try:
                        rp = str(p.resolve())
                    except OSError:
                        rp = str(p)
                    worktrees.append({
                        "path": rp,
                        "name": p.name or rp,
                        "branch": entry.get("branch", ""),
                        "head": entry.get("head", "")[:12],
                        "main": len(worktrees) == 0,
                    })
                entry = {}
                continue
            key, _, val = line.partition(" ")
            val = val.strip()
            if key == "worktree":
                entry["path"] = val
            elif key == "HEAD":
                entry["head"] = val
            elif key == "branch":
                entry["branch"] = val.removeprefix("refs/heads/")
            elif key == "bare":
                entry["bare"] = True
    return {"git": True, "root": str(root.resolve()), "current_branch": cur, "branches": branches, "worktrees": worktrees}


def copy(identity, chat, folder, *, base_branch: str | None = None, existing_path: str | None = None) -> dict:
    """Bind a chat to an isolated git worktree of `folder`:
    - When `existing_path` is provided, verifies it is a registered worktree of the same git
      repository and binds it with `managed=False` (never deleted when the chat is removed).
    - Otherwise creates a managed worktree at `worktrees/<chat>` on branch `harness/<chat>`,
      optionally branched from `base_branch`."""
    root = repository(folder)
    if root is None:
        raise ValueError("an isolated copy needs a git repository, and this folder is in none")
    resolved_folder = Path(folder).resolve()
    inside = resolved_folder.relative_to(root.resolve())

    if existing_path:
        wanted = Path(existing_path).expanduser().resolve()
        if not wanted.is_dir():
            raise ValueError("the chosen worktree directory does not exist")
        info = git_workspace_info(root)
        matched = next((wt for wt in info["worktrees"] if Path(wt["path"]).resolve() == wanted), None)
        if matched is None:
            raise ValueError("the chosen path is not a registered git worktree of this repository")
        branch = matched.get("branch") or _git(wanted, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        target_folder = (wanted / inside) if (wanted / inside).is_dir() else wanted
        return {
            "folder": str(target_folder),
            "root": str(wanted),
            "origin": str(resolved_folder),
            "branch": branch,
            "managed": False,
        }

    base = str(base_branch or "").strip()
    if base:
        if base.startswith("-") or ".." in base or any(ch.isspace() for ch in base):
            raise ValueError(f"invalid base branch {base!r}")
        verified = _git(root, "rev-parse", "--verify", "--quiet", base)
        if verified.returncode != 0:
            raise ValueError(f"base branch {base!r} does not exist in this repository")

    target = Path(identity.directory) / "worktrees" / identifier(chat)
    branch = f"harness/{identifier(chat)}"
    if not target.is_dir():
        target.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["worktree", "add", "-b", branch, str(target), *([base] if base else [])]
        made = _git(root, *cmd)
        if made.returncode != 0 and not base:  # the branch is there already (the copy was removed): on it again
            made = _git(root, "worktree", "add", str(target), branch)
        if made.returncode != 0:
            raise ValueError("git could not make the copy: " + " ".join((made.stderr or made.stdout).split())[:300])
    return {
        "folder": str(target / inside),
        "root": str(target),
        "origin": str(resolved_folder),
        "branch": branch,
        **({"base_branch": base} if base else {}),
        "managed": True,
    }


def drop_copy(meta: dict) -> bool:
    """Remove a chat's managed isolated copy when nothing in it is uncommitted (git refuses to
    remove one with changes; unmanaged pre-existing user worktrees are never removed)."""
    copied = meta.get("copy") or {}
    if copied.get("managed") is False:
        return False
    if not copied.get("root") or not copied.get("origin"):
        return False
    try:
        removed = _git(copied["origin"], "worktree", "remove", copied["root"]).returncode == 0
        if removed and str(copied.get("branch") or "").startswith("harness/"):
            _git(copied["origin"], "branch", "-d", copied["branch"])
        return removed
    except (OSError, subprocess.SubprocessError):
        return False


def worktree_status(meta: dict) -> dict:
    """Status of a chat's isolated git worktree: branch, base branch, ahead count, dirty files."""
    copied = meta.get("copy") or {}
    root, origin, branch = copied.get("root"), copied.get("origin"), copied.get("branch")
    if not root or not origin or not branch or not Path(root).is_dir():
        return {"is_worktree": False}
    base = copied.get("base_branch") or _git(origin, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "main"
    status = _git(root, "status", "--porcelain").stdout.splitlines()
    ahead_out = _git(origin, "rev-list", "--count", f"{base}..{branch}").stdout.strip()
    ahead = int(ahead_out) if ahead_out.isdigit() else 0
    return {"is_worktree": True, "branch": branch, "base_branch": base, "root": root,
            "origin": origin, "ahead": ahead, "dirty": len(status), "managed": copied.get("managed", True)}


def merge_copy(meta: dict) -> dict:
    """Merge a chat's isolated worktree branch back into its project's current branch."""
    info = worktree_status(meta)
    if not info.get("is_worktree"):
        raise ValueError("this chat does not work in a git worktree")
    if info["dirty"]:
        raise ValueError(f"commit or revert {info['dirty']} uncommitted change(s) in the worktree before merging")
    origin, branch, base = info["origin"], info["branch"], info["base_branch"]
    origin_dirty = _git(origin, "status", "--porcelain").stdout.splitlines()
    if origin_dirty:
        raise ValueError(f"project working tree ({base}) has uncommitted changes; commit or stash them first")
    merged = _git(origin, "merge", "--no-edit", branch)
    if merged.returncode != 0:
        _git(origin, "merge", "--abort")
        detail = " ".join((merged.stderr or merged.stdout).split())[:300]
        raise ValueError(f"merge conflict merging {branch} into {base}: {detail}")
    return {"merged": True, "branch": branch, "base_branch": base, "ahead": info["ahead"]}


def discard_copy(meta: dict) -> dict:
    """Force-remove a chat's managed isolated worktree and delete its harness/* branch."""
    info = worktree_status(meta)
    if not info.get("is_worktree"):
        raise ValueError("this chat does not work in a git worktree")
    if info.get("managed") is False:
        raise ValueError("this worktree belongs to your repository and was not created by The Harness")
    origin, root, branch = info["origin"], info["root"], info["branch"]
    removed = _git(origin, "worktree", "remove", "--force", root)
    if removed.returncode != 0:
        detail = " ".join((removed.stderr or removed.stdout).split())[:300]
        raise ValueError(f"could not remove worktree: {detail}")
    if branch.startswith("harness/"):
        _git(origin, "branch", "-D", branch)
    return {"discarded": True, "branch": branch}


def snapshot_folder(folder: Path | str | None) -> dict | None:
    """Create a lightweight, non-intrusive git snapshot of a working tree before a user turn.
    Uses `git stash create` (never touches HEAD, index, or `git stash list`) plus the list of
    pre-existing untracked files so rewinding can restore files accurately."""
    if not folder:
        return None
    root = repository(folder)
    if root is None:
        return None
    head = _git(root, "rev-parse", "--verify", "HEAD")
    if head.returncode != 0:
        return None
    head_sha = head.stdout.strip()
    stash = _git(root, "stash", "create")
    sha = stash.stdout.strip() if stash.returncode == 0 and stash.stdout.strip() else head_sha
    st = _git(root, "status", "--porcelain", "-uall")
    untracked = []
    if st.returncode == 0:
        for line in st.stdout.splitlines():
            if line.startswith("?? "):
                rel = line[3:].strip().strip('"').replace("\\", "/")
                if rel:
                    untracked.append(rel)
    return {"sha": sha, "head": head_sha, "root": str(root), "untracked": untracked[:500]}


def restore_folder(folder: Path | str | None, checkpoint: dict | None) -> bool:
    """Restore a git working tree to a previously captured snapshot_folder() checkpoint."""
    if not folder or not checkpoint or not checkpoint.get("sha"):
        return False
    root = repository(folder)
    if root is None:
        return False
    sha = str(checkpoint["sha"])
    if _git(root, "cat-file", "-e", sha).returncode != 0:
        raise ValueError(f"checkpoint {sha[:8]} is no longer present in git objects")
    # Restore tracked working tree files to the exact tree of `sha`, keeping HEAD and index clean
    res = _git(root, "read-tree", "--reset", "-u", sha)
    if res.returncode != 0:
        raise ValueError((res.stderr or res.stdout or "git read-tree failed").strip()[:300])
    _git(root, "reset", "--mixed", "HEAD")
    # Remove untracked files created after the checkpoint while preserving pre-existing untracked files
    keep_untracked = set(checkpoint.get("untracked") or ())
    st = _git(root, "status", "--porcelain", "-uall")
    if st.returncode == 0:
        base = root.resolve()
        for line in st.stdout.splitlines():
            if not line.startswith("?? "):
                continue
            rel = line[3:].strip().strip('"').replace("\\", "/")
            if not rel or rel in keep_untracked:
                continue
            target = (base / rel).resolve()
            if base in target.parents and target.exists():
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    try:
                        target.unlink()
                    except OSError:
                        pass
    return True


def proactive(identity, place: dict) -> str:
    """spaces.<id>.proactive for this identity: off, learn or do."""
    own = (identity.settings_section("spaces").get(place["id"]) or {}) if hasattr(identity, "settings_section") else {}
    value = place.get("proactive") or own.get("proactive")
    if value in PROACTIVE:
        return value
    if place.get("kind") == "space" and place.get("goal"):
        return "do"  # a group the owner gave it a goal in
    return DEFAULT_PROACTIVE.get(place.get("kind"), "off")


class Place:
    """A connected place: tells the life what happens there (`tell(place, entry)`)."""

    single_body = False

    def __init__(self, row, tell):
        self.row, self.id, self.kind, self.tell = row, row["id"], row["kind"], tell
        self.online = False

    def start(self) -> None:
        self.online = True

    def close(self) -> None:
        self.online = False

    def describe(self) -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.row.get("title"), "online": self.online,
                "single_body": self.single_body}


class SpacePlace(Place):
    """A space entered at its address; started first when a package serves it."""

    def __init__(self, row, tell, *, key=None, folder=None):
        super().__init__(row, tell)
        self.key, self.folder = key, folder
        self.environment = None
        self.child = None
        self._closing = False

    def _serve(self) -> str:
        args = [sys.executable, "-m", "harness.space.serve", *self.row["serve"]]
        if self.key is not None and "--owner" not in args:
            # The identity this account belongs to may take the owner role there.
            args += ["--owner", self.key.identity]
        from harness.paths import python_path

        log = Path(self.folder or ".") / "logs" / f"place-{self.id}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        secrets = {}
        if self.row.get("secrets"):
            from harness.sdk import Credentials, data

            kept = Credentials(data())
            secrets = {name: kept.secret(key) for name, key in self.row["secrets"].items() if kept.secret(key)}
        self.child = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=log.open("ab"), cwd=self.folder,
                                      env={**os.environ, **secrets,
                                           "PYTHONPATH": python_path(os.environ.get("PYTHONPATH"))},
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = self.child.stdout.readline()
        if not line:
            raise RuntimeError(f"the space of {self.id} did not start (exit {self.child.poll()})")
        return json.loads(line)["space"]

    def start(self) -> None:
        threading.Thread(target=self._enter, name=f"place-{self.id}", daemon=True).start()

    def _enter(self) -> None:
        from harness.space.environment import SpaceEnvironment

        told, wait = None, 10
        while not self._closing:
            try:
                address = self.row.get("address") or self._serve()
                role = "owner" if self.row.get("serve") and self.key is not None else None
                self.environment = SpaceEnvironment.connect(address, key=self.key, timeout=60, role=role)
                self.presence = self.environment.presence
                self.environment.listen(lambda entry: self.tell(self.id, entry))
                self.environment.on_outcome(lambda outcome, verb: self.tell(self.id, {
                    "type": "asp.outcome", "verb": verb, "end": getattr(outcome.end, "value", outcome.end),
                    "reason": getattr(outcome.reason, "code", None) if outcome.reason else None,
                    "source": f"presence/{self.presence}"}))
                self.online = True
                self.tell(self.id, {"type": "place.online", "data": {"online": True}, "source": "place"})
                return
            except Exception as error:  # an environment that is not there yet: tried again, less often
                self.online = False
                reason = f"{type(error).__name__}: {error}"
                if reason != told:   # told once, not every try
                    told = reason
                    self.tell(self.id, {"type": "place.offline", "data": {"reason": reason}, "source": "place"})
                if self.child is not None and self.child.poll() is None:
                    self.child.terminate()
                time.sleep(wait)
                wait = min(wait * 2, 300)

    def vocabulary(self) -> dict:
        return self.environment.vocabulary() if self.environment is not None else {}

    def act(self, verb, args=None, object=None):
        """One action in the space: its outcome {end, result, reason}."""
        if self.environment is None:
            return {"end": "refused", "reason": "the place is not connected"}
        outcome = self.environment.participant.act(verb, object, args or {}, id=self.environment.next_id(),
                                                   timeout=90)
        end = getattr(outcome.end, "value", outcome.end)
        reason = outcome.reason
        return {"end": end, "result": outcome.result,
                "reason": (getattr(reason, "code", None) or str(reason)) if reason else None}

    def close(self) -> None:
        self._closing = True
        if self.environment is not None:
            self.environment.close()
        if self.child is not None and self.child.poll() is None:
            self.child.terminate()
        super().close()


class FolderPlace(Place):
    """A project folder: its changes are events; its declared check, run after a change,
    ends with an outcome (done when it passes, failed with its output when not)."""

    def __init__(self, row, tell):
        super().__init__(row, tell)
        self.folder = Path(row["folder"])
        self._stop = threading.Event()
        self._seen = None
        self._git = None

    def describe(self) -> dict:
        # where it is, and whether a chat can work in an isolated copy of it (a git worktree)
        if self._git is None:
            self._git = repository(self.folder) is not None
        return {**super().describe(), "folder": str(self.folder), "git": self._git}

    def _snapshot(self) -> dict:
        found = {}
        for root, folders, files in os.walk(self.folder):
            folders[:] = [name for name in folders if name not in IGNORED]
            for name in files:
                path = Path(root) / name
                try:
                    found[str(path.relative_to(self.folder))] = path.stat().st_mtime_ns
                except OSError:
                    pass
        return found

    def start(self) -> None:
        self.online = True
        self._seen = self._snapshot()
        threading.Thread(target=self._watch, name=f"place-{self.id}", daemon=True).start()
        if self.row.get("check"):
            # Where the check stands when it is connected (or the life starts again).
            threading.Thread(target=self.check, name=f"check-{self.id}", daemon=True).start()

    def _git_snapshot(self) -> dict | None:
        """Lightweight bounded git snapshot (branch, HEAD, dirty count); called ONLY on
        connect and after debounced file changes, never on empty 3s polls."""
        if not (self.folder / ".git").exists():
            return None
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            br = subprocess.run(
                ["git", "-C", str(self.folder), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, timeout=0.5, stdin=subprocess.DEVNULL, **flags,
            )
            if br.returncode != 0:
                return None
            head = subprocess.run(
                ["git", "-C", str(self.folder), "rev-parse", "--short", "HEAD"],
                capture_output=True, text=True, timeout=0.5, stdin=subprocess.DEVNULL, **flags,
            )
            st = subprocess.run(
                ["git", "-C", str(self.folder), "status", "--porcelain"],
                capture_output=True, text=True, timeout=0.5, stdin=subprocess.DEVNULL, **flags,
            )
            dirty_lines = [ln for ln in (st.stdout or "").splitlines() if ln.strip()] if st.returncode == 0 else []
            return {
                "branch": br.stdout.strip(),
                "head": head.stdout.strip() if head.returncode == 0 else "",
                "dirty": len(dirty_lines),
            }
        except (OSError, subprocess.SubprocessError):
            return None

    def _watch(self) -> None:
        pending, since = set(), 0.0
        while not self._stop.wait(LOOK_SECONDS):
            now = self._snapshot()
            changed = {path for path in set(now) | set(self._seen) if now.get(path) != self._seen.get(path)}
            self._seen = now
            if changed:
                pending |= changed
                since = time.time()
                continue
            if pending and time.time() - since >= QUIET_SECONDS:
                files = sorted(pending)[:50]
                pending = set()
                git_info = self._git_snapshot()
                payload = {"files": files, **({"git": git_info} if git_info else {})}
                self.tell(self.id, {"type": "folder.changed", "data": payload, "source": "outside"})
                if self.row.get("check") and not all(fnmatch.fnmatch(f, "*.md") for f in files):
                    self.check()

    def check(self) -> dict:
        """Run the declared check now: an outcome of the verb folder.check."""
        command = self.row["check"]
        started = time.time()
        try:
            done = subprocess.run(command, shell=True, cwd=self.folder, capture_output=True, text=True,
                                  timeout=float(self.row.get("check_timeout") or 900), encoding="utf-8",
                                  errors="replace")
            end = "done" if done.returncode == 0 else "failed"
            output = (done.stdout + done.stderr)[-4000:]
            code = done.returncode
        except subprocess.TimeoutExpired:
            end, output, code = "failed", "the check ran out of time", None
        outcome = {"type": "asp.outcome", "verb": "folder.check", "end": end, "source": "place",
                   "data": {"command": command, "exit": code, "output": output, "seconds": round(time.time() - started, 1)}}
        self.tell(self.id, outcome)
        return outcome

    def close(self) -> None:
        self._stop.set()
        super().close()


class SshPlace(Place):
    """A remote project connected over SSH (user@host:/path)."""

    def __init__(self, row, tell):
        super().__init__(row, tell)
        self.host = str(row.get("host") or "")
        self.user = str(row.get("user") or "")
        self.port = row.get("port")
        self.folder = str(row.get("folder") or "~")
        self.target = str(row.get("target") or (f"{self.user}@{self.host}" if self.user else self.host))

    def describe(self) -> dict:
        return {
            **super().describe(),
            "host": self.host,
            "user": self.user,
            "port": self.port,
            "folder": self.folder,
            "target": self.target,
            "ssh": True,
            "git": False,
        }


class TaskPlace(Place):
    """A browser or the desktop: reached through the task engine's environment of that kind."""

    def __init__(self, row, tell):
        super().__init__(row, tell)
        self.single_body = row["kind"] in SINGLE_BODY


def open_place(row, tell, *, key=None, folder=None) -> Place:
    if row["kind"] == "space":
        return SpacePlace(row, tell, key=key, folder=folder)
    if row["kind"] == "folder":
        return FolderPlace(row, tell)
    if row["kind"] == "ssh":
        return SshPlace(row, tell)
    return TaskPlace(row, tell)
