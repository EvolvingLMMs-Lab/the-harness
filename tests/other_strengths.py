"""Other ways to compute the strengths of signals, each in place of `harness_agent.world.signals`, and all else as it is.

    python other_strengths.py <way> <tests, as for unittest>
"""

from __future__ import annotations

import os
import subprocess
import sys
import types
import unittest
from pathlib import Path

LISTED = '''
def listed(places):
    found, ahead = [], list(places)
    while ahead:
        place = ahead.pop()
        if received(MOST, place.distance) > 0:
            found += [(obj, received(strength, place.distance)) for strength, obj in place.signals()]
            ahead += place.places()
    yield from sorted((one for one in found if one[1] > 0), key=lambda one: -one[1])
'''

WAYS = {
    # From 0 to 30. All are the same, and each step takes as much.
    "all the same": '''
MOST = 30.0
LEAST_RECEIVED = 0.0001

def strengths(creations, seed, others):
    return [30.0 for _ in creations]

def received(strength, distance):
    return max(0.0, strength - 4 * distance)
''' + LISTED,
    # From 0 to 1. Each is drawn, and each step takes a share of what is left.
    "a share each step": '''
import random

MOST = 1.0
LEAST_RECEIVED = 0.05  # so that nothing is received eleven steps away: the farther, the longer the tests take

def strengths(creations, seed, others):
    return [random.Random(seed + creation.name.encode("utf-8", "surrogatepass")).uniform(0.5, 1.0) for creation in creations]

def received(strength, distance):
    left = strength * 0.75 ** distance
    return left if left >= LEAST_RECEIVED else 0.0
''' + LISTED,
}


def put_in_place(way: str) -> None:
    """Before anything of the world is imported."""
    import harness_agent

    stand_in = types.ModuleType("harness_agent.world.signals")
    exec(WAYS[way], stand_in.__dict__)
    package = types.ModuleType("harness_agent.world")
    package.__path__ = [str(path) + "/world" for path in harness_agent.__path__]
    sys.modules["harness_agent.world"] = package
    sys.modules[stand_in.__name__] = package.signals = stand_in
    with open(package.__path__[0] + "/__init__.py", encoding="utf-8") as file:
        exec(compile(file.read(), "world", "exec"), package.__dict__)


class OtherWaysCase(unittest.TestCase):
    """The same tests with each of the other ways, and nothing else is another."""

    def holds_with_another_way(self, names):
        for way in WAYS:
            with self.subTest(way):
                done = subprocess.run([sys.executable, str(Path(__file__).resolve()), way, *names], capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=3600, env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path), "PYTHONIOENCODING": "utf-8"})
                self.assertEqual(done.returncode, 0, done.stderr[-6000:])
                self.assertIn("OK", done.stderr)


if __name__ == "__main__":
    put_in_place(sys.argv[1])
    unittest.main(module=None, argv=["x", *sys.argv[2:]])
