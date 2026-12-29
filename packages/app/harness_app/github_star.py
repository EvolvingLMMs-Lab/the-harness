"""/api/app/github_star: star the Harness repository on GitHub with the account of the local `gh` command line.

    POST {action: "star"}   `gh api -X PUT user/starred/<repo>`: {starred}, false when there is no `gh`, nobody is
                            signed in to it, or GitHub refused. The page opens the repository in the browser then.

GitHub is asked nothing else: only what the user pressed reaches it."""
from __future__ import annotations

import os
import shutil
import subprocess

from harness.sdk import hidden_window_kwargs

REPO = "EvolvingLMMs-Lab/the-harness"


def star_repository(*, runner=None, which=None) -> dict:
    """Star the repository with the account that `gh` is signed in to."""
    gh = (which or shutil.which)("gh")
    if not gh:
        return {"starred": False}
    try:
        done = (runner or subprocess.run)([gh, "api", "-X", "PUT", f"user/starred/{REPO}"], capture_output=True, text=True, encoding="utf-8",
                                          errors="replace", stdin=subprocess.DEVNULL, timeout=8.0, env={**os.environ, "GH_PROMPT_DISABLED": "1"},
                                          **hidden_window_kwargs())
    except (OSError, subprocess.SubprocessError):
        return {"starred": False}
    return {"starred": done.returncode == 0}


def github_star(server, body):
    """POST {action: "star"}: star it."""
    if body.get("action") != "star":  # in the address of a GET it would be a list
        raise ValueError('action is "star"')
    return star_repository()
