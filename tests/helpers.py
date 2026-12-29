"""Source paths for public checks; no optional benchmark configuration."""
from pathlib import Path
from contextlib import contextmanager
import os
import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
# Tests never ask PyPI for a newer release (harness/update.py).
os.environ.setdefault("HARNESS_UPDATE_CHECK", "0")
# Nor read the terminal chat in the language of the computer, where that is not said here (Windows).
os.environ.setdefault("LANG", "en_US.UTF-8")


@contextmanager
def speaking(language: str):
    """This process speaks `language` (harness/words.py), and then what it spoke before."""
    from harness import words

    before = words.spoken()
    words.speak(language)
    try:
        yield
    finally:
        words.speak(before)


def in_language(language: str, say, *given, **named):
    """What `say` gives while this process speaks `language`."""
    with speaking(language):
        return say(*given, **named)
