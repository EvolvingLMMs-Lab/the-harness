"""Weights & Biases runs as a space: runs of your projects that finish, fail, crash or are killed.

Each poll reads the latest runs of each project of the entity (the account's own by default, or
`entity`) through W&B's GraphQL API, and tells a run once when it ends, as `wandb.run` in the
project's chat (`wandb:<project>`). A run that ended before it first connected is not told. By
default only a failed or crashed run wakes the agent (`wake = failed`); `all` wakes it for every
ended run, `off` for none.

It signs in as `wandb login` does: WANDB_API_KEY, or the key `wandb login` keeps for api.wandb.ai
in ~/.netrc (~/_netrc on Windows). The space keeps no key and sends it only to W&B.

    python -m harness.space.serve wandb --config wandb.json
"""

from __future__ import annotations

import base64
import netrc
import os
from pathlib import Path

from harness_watch.feed import Item, WatchError, serve_main
from harness_watch.huggingface import get_json

POLL_SECONDS = 1800.0
API = "https://api.wandb.ai/graphql"
PROJECTS_MAX, RUNS_MAX = 50, 20
ENDED = ("finished", "failed", "crashed", "killed")
FAILED = ("failed", "crashed")

PROJECTS = """query Projects($entity: String) {
  models(entityName: $entity, first: %d) { edges { node { name } } }
}""" % PROJECTS_MAX
RUNS = """query Runs($entity: String!, $project: String!) {
  project(name: $project, entityName: $entity) {
    runs(first: %d, order: "-created_at") { edges { node { name displayName state } } }
  }
}""" % RUNS_MAX


def wandb_key() -> str:
    key = os.environ.get("WANDB_API_KEY")
    if key:
        return key
    entry = None
    for file in (None, Path.home() / "_netrc"):  # ~/.netrc, then _netrc, where `wandb login` writes on Windows
        try:
            entry = netrc.netrc(file and str(file)).authenticators("api.wandb.ai")
        except (OSError, netrc.NetrcParseError):
            entry = None
        if entry and entry[2]:
            break
    if not entry or not entry[2]:
        raise WatchError("watch.missing", "Weights & Biases is not signed in: run `wandb login`")
    return entry[2]


class WandB:
    namespace, event = "wandb", "wandb.run"
    event_line = "Weights & Biases runs that finished, failed, crashed or were killed"
    item_line = "A run that ended: `entity`, `project`, `run`, `name`, `state`, `url`."
    login_text = "Run `wandb login` (or set WANDB_API_KEY), then wait for the next poll."
    poll = POLL_SECONDS
    problem = None

    def __init__(self, entity: str | None = None, get=get_json, key=wandb_key):
        self.entity, self.get, self.key = entity or None, get, key
        self.viewer: str | None = None          # the key's own entity, asked once

    def _query(self, query: str, variables: dict) -> dict:
        auth = base64.b64encode(f"api:{self.key()}".encode()).decode()
        found = self.get(API, {"Authorization": "Basic " + auth}, {"query": query, "variables": variables})
        if not isinstance(found, dict) or found.get("errors"):
            raise WatchError("watch.failed", f"W&B: {str((found or {}).get('errors'))[:300]}")
        return found.get("data") or {}

    def take(self, seen: dict) -> list[Item]:
        self.problem = None
        entity = self.entity or self.viewer
        if not entity:
            entity = (self._query("query { viewer { entity } }", {}).get("viewer") or {}).get("entity")
            if not entity:
                raise WatchError("watch.failed", "W&B gave no entity for this key")
            self.viewer = entity
        edges = (self._query(PROJECTS, {"entity": entity}).get("models") or {}).get("edges") or []
        projects = [edge["node"]["name"] for edge in edges]
        runs_seen = seen.setdefault("runs", {})
        items, failed = [], []
        for project in projects:
            try:
                runs = ((self._query(RUNS, {"entity": entity, "project": project}).get("project") or {})
                        .get("runs") or {}).get("edges") or []
            except WatchError as error:          # the other projects still count, and are saved
                failed.append((project, error))
                continue
            first = project not in seen.setdefault("projects", [])
            prefix, shown = f"{entity}/{project}/", set()
            for edge in reversed(runs):                  # oldest first
                run = edge.get("node") or {}
                path, state = prefix + str(run.get("name")), run.get("state")
                shown.add(path)
                if state not in ENDED or runs_seen.get(path) == state:
                    continue
                runs_seen[path] = state
                if first:                                # its starting point
                    continue
                name = run.get("displayName") or run.get("name")
                items.append(Item(
                    key=f"{path}|{state}", within=[{"kind": "project", "id": f"{entity}/{project}", "name": project}, {"kind": "run", "id": f"{entity}/{project}/{run.get('name')}", "name": str(name)}],
                    text=f"W&B {project}: run {name} {state}",
                    data={"entity": entity, "project": project, "run": run.get("name"), "name": name, "state": state,
                          "url": f"https://wandb.ai/{entity}/{project}/runs/{run.get('name')}",
                          "sources": [f"https://wandb.ai/{entity}/{project}", f"https://wandb.ai/{entity}"]}))
            # A run that left the project's latest runs never comes back into them, so only the
            # runs shown now are kept: `seen` stays bounded and nothing still shown is forgotten.
            for path in [path for path in runs_seen if path.startswith(prefix) and path not in shown]:
                del runs_seen[path]
            if first:
                seen["projects"].append(project)
        if failed:
            text = "; ".join(f"{project}: {error}" for project, error in failed)[:400]
            if len(failed) == len(projects):
                raise WatchError(failed[0][1].code, text)
            self.problem = f"{len(failed)} of {len(projects)} projects failed: {text}"
        return items

def main(argv=None) -> int:
    def make(args, settings):
        return WandB(entity=args.entity if args.entity is not None else settings.get("entity"))

    return serve_main(make, "the-harness space wandb", "Weights & Biases runs as a space", argv,
                      extra=lambda p: p.add_argument("--entity", help="the user or team whose projects to watch"))


if __name__ == "__main__":
    raise SystemExit(main())
