"""A printed line that goes on, where the terminal is too narrow for it, under its text and not under its mark:

      ⎿  Worked for 24s · 44.6k tokens · Read 3 ·
         Edited 3 · Ran 3
"""
import re

from rich.text import Text

from ..core.format import cells

START = re.compile(r"\s*(?:[-\d]{2}(?::[-\d]{2}){2}  )?(?:[●⎿] +)?")  # what is before the text: space, the time in the transcript, the mark of a step or of what became of it


class Line:
    """One such line, or several of them. How wide the terminal is says who prints it, each time."""

    def __init__(self, text: str, style: str = ""):
        self.plain, self.style = text, style

    def __str__(self):
        return self.plain

    def wrap(self, console, width: int) -> list[str]:
        rows = []
        for line in self.plain.expandtabs().split("\n"):
            start = START.match(line)[0]
            if cells(start) * 2 > width:  # too narrow for that
                start = ""
            for row in Text(line[len(start):]).wrap(console, width - cells(start), overflow="fold") or [Text()]:
                rows.append(start + row.plain)
                start = " " * cells(start)
        return rows

    def __rich_console__(self, console, options):
        yield Text("\n".join(self.wrap(console, options.max_width)), style=self.style)
