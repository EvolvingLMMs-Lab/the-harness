"""The person stops a wake before its model has begun, as while it waits for its turn among those that execute at once: that is no problem of the model."""

from __future__ import annotations

import threading
import time
import unittest

from test_life_agent import AgentCase  # first: it finds the packages
from test_life_world import until

from harness_agent.world.backends import Refused


class StoppedBeforeItBeganTests(AgentCase):
    def waits_for_its_turn(self, error):
        """A model that does not begin: it waits as `world_ask.AtOnce.one` does, and raises once its wake is to stop."""
        waiting = threading.Event()

        def ask(context, *, on_begin, call):
            call.waits()
            waiting.set()
            while not (why := call.to_stop()):
                time.sleep(0.01)
            raise error(why)

        self.ada.given_ask = ask
        return waiting

    def test_a_wake_that_is_stopped_while_it_waits_leaves_no_problem(self):
        waiting = self.waits_for_its_turn(lambda why: Refused(f"the wake is to stop: {why}"))
        self.say("quick stop")
        self.assertTrue(waiting.wait(20))
        self.assertTrue(self.ask("stop")["stopped"])
        self.assertTrue(until(lambda: not self.ask("chat")["busy"]))
        self.settled(self.ada)
        self.assertEqual((self.ask("life")["problem"], self.ask("chat")["problem"]), (None, None))

    def test_one_that_fails_without_being_stopped_is_a_problem(self):
        def ask(context, *, on_begin, call):
            raise RuntimeError("the line is dead")

        self.ada.given_ask = ask
        self.say("hello")
        self.assertTrue(until(lambda: self.ask("life")["problem"] is not None))
        self.assertEqual(self.ask("life")["problem"]["state"], "not begun")


if __name__ == "__main__":
    unittest.main()
