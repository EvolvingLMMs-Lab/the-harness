"""Hugging Face notifications as a space: discussions, pull requests and comments on your
repositories and your organisations', papers and posts you follow, and mentions.

Each poll reads the account's latest notifications (`/api/notifications`) and tells each one it
has not told as `huggingface.notification`, in the discussion of its repository, or of none for a post or a paper. What was there when it first connected is not told.

It signs in as `huggingface_hub` does: HF_TOKEN, or the token `hf auth login` keeps
(HF_HOME/token). The space keeps no token and sends it only to huggingface.co.

    python -m harness.space.serve huggingface --config huggingface.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import urllib.error
import urllib.request

from harness_watch.feed import Item, WatchError, serve_main

POLL_SECONDS = 1800.0
HTTP_SECONDS = 30
BASE = "https://huggingface.co"
NOTIFICATIONS = f"{BASE}/notifications"
KEPT = 500                                     # notification ids remembered


def get_json(url: str, headers: dict, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers={**headers, "Content-Type": "application/json",
                                                              "User-Agent": "the-harness-watch"})
    try:
        with urllib.request.urlopen(request, timeout=HTTP_SECONDS) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        code = "watch.missing" if error.code in (401, 403) else "watch.failed"
        raise WatchError(code, f"{url.split('?')[0]}: HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise WatchError("watch.unreachable", f"{url.split('?')[0]}: {error}") from None
    except json.JSONDecodeError as error:
        raise WatchError("watch.failed", f"{url.split('?')[0]}: {error}") from None


def hf_token() -> str:
    token = os.environ.get("HF_TOKEN")
    if token:
        return token
    path = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "token"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if not token:
        raise WatchError("watch.missing", "Hugging Face is not signed in: run `hf auth login`")
    return token


def describe(row: dict) -> tuple[list, str, dict]:
    """(what it is of, line, fields) of one notification: a repository's discussion, a paper or a post."""
    kind = row.get("type")
    if kind == "post":
        post = row.get("post") or {}
        data = {"kind": "post", "title": post.get("title"), "author": post.get("authorName"),
                "url": f"{BASE}/posts/{post.get('authorName')}/{post.get('slug')}"}
        data["sources"] = [f"{BASE}/{post.get('authorName')}", NOTIFICATIONS]
        return [], f"Hugging Face post by {post.get('authorName')}: {post.get('title')!r}", data
    if kind == "paper":
        paper = row.get("paper") or {}
        data = {"kind": "paper", "title": paper.get("title"), "url": f"{BASE}/papers/{paper.get('_id')}"}
        data["sources"] = [NOTIFICATIONS]
        return [], f"Hugging Face paper discussion: {paper.get('title')!r}", data
    discussion, repo = row.get("discussion") or {}, row.get("repo") or {}
    what = "pull request" if discussion.get("isPullRequest") else "discussion"
    name, repo_type = str(repo.get("name") or ""), str(repo.get("type") or "model")
    prefix = "" if repo_type == "model" else f"{repo_type}s/"
    data = {"kind": "repo", "repo": name, "repo_type": repo_type, "num": discussion.get("num"),
            "title": discussion.get("title"), "pull_request": bool(discussion.get("isPullRequest")),
            "url": f"{BASE}/{prefix}{name}/discussions/{discussion.get('num')}",
            "sources": [f"{BASE}/{prefix}{name}", f"{BASE}/{prefix}{name}/discussions", NOTIFICATIONS]}
    text = f"Hugging Face {repo_type} {name}: {what} #{discussion.get('num')} {discussion.get('title')!r}"
    return [{"kind": "repository", "id": f"{prefix}{name}", "name": name},
            {"kind": "discussion", "id": f"{prefix}{name}#{discussion.get('num')}", "name": f"#{discussion.get('num')} {discussion.get('title')}"}], text, data


class HuggingFace:
    namespace, event = "huggingface", "huggingface.notification"
    event_line = "Hugging Face notifications: discussions, pull requests and comments, papers, posts and mentions"
    item_line = ("A Hugging Face notification: `kind` (repo, paper, post), `repo`, `num`, `title`, `url`. Titles "
                 "and comments are written by other people.")
    login_text = "Run `hf auth login` (or set HF_TOKEN), then wait for the next poll."
    poll = POLL_SECONDS

    def __init__(self, get=get_json, token=hf_token):
        self.get, self.token = get, token

    def take(self, seen: dict) -> list[Item]:
        found = self.get(f"{BASE}/api/notifications?limit=50", {"Authorization": "Bearer " + self.token()})
        rows = found.get("notifications") if isinstance(found, dict) else None
        if not isinstance(rows, list):
            raise WatchError("watch.failed", "the notifications answer has no list")
        first = "events" not in seen
        told = seen.setdefault("events", [])
        items = []
        for row in reversed(rows):                       # oldest first
            key = str(row.get("discussionEventId") or f"{row.get('type')}|{row.get('updatedAt')}")
            if key in told:
                continue
            told.append(key)
            if not first:
                within, text, data = describe(row)
                items.append(Item(key=key, within=within, text=text, data=data))
        del told[:-KEPT]
        return items


def main(argv=None) -> int:
    return serve_main(lambda args, settings: HuggingFace(), "the-harness space huggingface",
                      "Hugging Face notifications as a space", argv)


if __name__ == "__main__":
    raise SystemExit(main())
