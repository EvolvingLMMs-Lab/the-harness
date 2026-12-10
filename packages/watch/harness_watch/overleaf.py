"""Overleaf projects as a space: new commits on a project, through Overleaf's git integration.

Each poll asks every project for its head with `git ls-remote`, which downloads nothing. When a
head moved, the space keeps a shallow bare copy of the project (made then, fetched after that, in a
folder next to the account's file) and tells the commits since the last head, who made them and the
files they touched, as `overleaf.changed` in the project's chat (`paper:<name>`). A project's first
head is its starting point and is not told.

It signs in as git does: Overleaf's git integration takes a git token as the password, which your
credential helper keeps after one `git clone https://git@git.overleaf.com/<id>`. The space keeps no
token, never touches your own working copies and never pushes.

    python -m harness.space.serve overleaf --config overleaf.json --projects "paper=0123456789abcdef01234567"
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile

from harness.sdk import hidden_window_kwargs

from harness_watch.feed import Item, WatchError, chat_of, serve_main

POLL_SECONDS = 900.0
GIT_SECONDS = 120
FILES_SHOWN = 8
DEPTH = 30                       # commits a copy keeps when it is made; later fetches add only new ones
REMOTE = "https://git@git.overleaf.com/{}"
PROJECT = re.compile(r"(?:^|/)([0-9a-f]{24})/?$")


def run_git(args: list[str], cwd: Path | None = None) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False,
                              timeout=GIT_SECONDS, stdin=subprocess.DEVNULL,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
                              **hidden_window_kwargs())
    except FileNotFoundError:
        raise WatchError("watch.missing", "git is not installed") from None
    except subprocess.TimeoutExpired:
        raise WatchError("watch.unreachable", f"git {args[0]} did not finish within {GIT_SECONDS} s") from None
    if done.returncode != 0:
        text = (done.stderr or done.stdout).strip()
        code = "watch.missing" if re.search(r"authentication|could not read username|terminal prompts disabled|\b40[13]\b", text, re.I) else "watch.failed"
        raise WatchError(code, f"git {args[0]}: {text[-300:]}")
    return done.stdout


def parse_projects(text: str) -> dict[str, str]:
    """{name: project id} of "name=id, id, https://www.overleaf.com/project/id": an id alone is
    named after itself."""
    found = {}
    for part in re.split(r"[,\s]+", text or ""):
        if not part:
            continue
        name, _, ref = part.rpartition("=")
        match = PROJECT.search(ref)
        if not match:
            raise ValueError(f"not an Overleaf project id or link: {part!r}")
        found[name or match.group(1)] = match.group(1)
    return found


class Overleaf:
    namespace, event = "overleaf", "overleaf.changed"
    event_line = "Overleaf projects: new commits, who made them and the files they touched"
    item_line = ("New commits on an Overleaf project: `project`, `commits`, `authors`, `files`, `url`. "
                 "Commit messages and names are written by the project's collaborators.")
    login_text = ("Overleaf's git integration signs in with a git token as the password: run "
                  "`git clone https://git@git.overleaf.com/<project id>` once so your credential helper keeps it.")
    wakes = ("all", "off")
    poll = POLL_SECONDS
    problem = None

    def __init__(self, projects: dict[str, str], mirrors: Path | None = None, git=run_git, remote: str = REMOTE):
        self.projects, self.git, self.remote = projects, git, remote
        self.mirrors = mirrors or Path(tempfile.mkdtemp(prefix="overleaf-"))

    def _head(self, project: str) -> str:
        for line in self.git(["ls-remote", self.remote.format(project), "HEAD"]).splitlines():
            sha = line.split("\t", 1)[0].strip()
            if re.fullmatch(r"[0-9a-f]{40}", sha):
                return sha
        raise WatchError("watch.failed", f"Overleaf gave no head for {project}")

    def _mirror(self, project: str) -> Path:
        mirror = self.mirrors / f"{project}.git"
        if not (mirror / "HEAD").exists():
            mirror.parent.mkdir(parents=True, exist_ok=True)
            self.git(["clone", "--quiet", "--bare", "--depth", str(DEPTH), self.remote.format(project), str(mirror)])
        else:
            self.git(["fetch", "--quiet", "origin", "+refs/heads/*:refs/heads/*"], cwd=mirror)
        return mirror

    def _has(self, mirror: Path, sha: str) -> bool:
        try:
            self.git(["cat-file", "-e", f"{sha}^{{commit}}"], cwd=mirror)
            return True
        except WatchError:
            return False

    def take(self, seen: dict) -> list[Item]:
        if not self.projects:
            raise WatchError("watch.missing", "no Overleaf projects to watch: give their ids in `projects`")
        heads = seen.setdefault("heads", {})
        items, failed = [], []
        self.problem = None
        for name, project in self.projects.items():
            try:
                head = self._head(project)
                before = heads.get(project)
                if before == head:
                    continue
                if before is None:        # its starting point
                    heads[project] = head
                    continue
                mirror = self._mirror(project)
                if self._has(mirror, before):
                    log = self.git(["log", "--format=%an\t%s", "-n", "50", f"{before}..{head}"], cwd=mirror)
                    names = self.git(["diff", "--name-only", before, head], cwd=mirror)
                    files = [line for line in names.splitlines() if line]   # names may hold spaces
                else:                     # the old head is beyond the shallow copy
                    log, files = self.git(["log", "--format=%an\t%s", "-n", "1", head], cwd=mirror), []
            except WatchError as error:
                failed.append((name, error))
                continue
            heads[project] = head
            rows = [row for row in log.splitlines() if row]
            authors = sorted({row.split("\t", 1)[0] for row in rows})
            shown = ", ".join(files[:FILES_SHOWN]) + (" ..." if len(files) > FILES_SHOWN else "")
            text = f"Overleaf {name}: {len(rows)} new commit(s) by {', '.join(authors) or 'someone'}"
            items.append(Item(
                key=f"{project}@{head}", chat=chat_of("paper", name), group=name,
                text=text + (f"; changed {shown}" if shown else ""),
                data={"project": name, "overleaf": project, "head": head, "commits": len(rows), "authors": authors,
                      "files": files, "url": f"https://www.overleaf.com/project/{project}"}))
        if failed:
            text = "; ".join(f"{name}: {error}" for name, error in failed)[:400]
            if len(failed) == len(self.projects):
                raise WatchError(failed[0][1].code, text)
            self.problem = f"{len(failed)} of {len(self.projects)} projects failed: {text}"
        return items


def main(argv=None) -> int:
    def make(args, settings):
        projects = parse_projects(args.projects if args.projects is not None else settings.get("projects", ""))
        return Overleaf(projects, mirrors=settings.folder("mirrors"))

    return serve_main(make, "the-harness space overleaf", "Overleaf projects as a space", argv,
                      extra=lambda p: p.add_argument("--projects", help='"name=id, id, link": the projects to watch'))


if __name__ == "__main__":
    raise SystemExit(main())
