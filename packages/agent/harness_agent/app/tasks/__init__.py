"""The tasks: what participants ask of each other or of themselves, and what the App suggests at the beginning.

A task is `/App/tasks/<number>`, numbered from 1 in the order they were created. The programs `create`, `claim` and
`read` of the tasks are for every object, and they are all there is from outside. Which kinds of tasks there are, when
one is completed, when one appears and what follows are behind them (`programs`, with its numbers and texts in
`defaults`), and nothing else in the world knows of it. To replace them is to replace this folder.
"""

from __future__ import annotations

from harness_agent.app.tasks.programs import CLAIM, CREATE, NAME, TASKS

__all__ = ["CLAIM", "CREATE", "NAME", "TASKS"]
