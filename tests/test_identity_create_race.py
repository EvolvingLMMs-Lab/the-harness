"""Two creations of one identity id at once: one creates it, the other is refused."""
from pathlib import Path
import sys
import tempfile
import threading
from unittest import TestCase, mock

import helpers  # noqa: F401  (source paths)
sys.path.insert(0, str(helpers.ROOT / "packages" / "agent"))
from harness_agent.memory import state
from harness_agent.memory.state import IdentityError


class CreateRaceTests(TestCase):
    def test_two_creations_of_one_id_at_once_leave_one_winner(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "agents"
        listed, together = state.identities, threading.Barrier(2)

        def both_look_before_either_creates(*arguments):
            found = listed(*arguments)
            try:
                together.wait(timeout=1.0)
            except threading.BrokenBarrierError:  # the other one waits its turn
                pass
            return found

        results = {}

        def create(display):
            try:
                results[display] = state.create("same", display=display, root=root)
            except IdentityError as error:
                results[display] = error

        with mock.patch.object(state, "identities", both_look_before_either_creates):
            threads = [threading.Thread(target=create, args=(display,)) for display in ("Alice", "Bob")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        made = [display for display, result in results.items() if isinstance(result, state.Identity)]
        refused = [result for result in results.values() if isinstance(result, IdentityError)]
        self.assertEqual(len(made), 1, results)
        self.assertEqual([str(error) for error in refused], ["identity 'same' exists already"])
        self.assertEqual(state.Identity("same", root=root, create=False).name, made[0])
        self.assertEqual(state.identities(root), ["same"])

    def test_a_refused_creation_leaves_no_folder_of_identities_behind(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "agents"
        with self.assertRaises(ValueError):
            state.create("not an id!", root=root)
        self.assertFalse(root.exists())
