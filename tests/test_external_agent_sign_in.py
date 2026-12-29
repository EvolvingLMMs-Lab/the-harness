"""Signing in to an external agent through the agent itself: the ways it is offered with, its command where that is the only way, and its end when the user goes elsewhere."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/external-agents"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

from harness_external_agents import host

NAME = "acp:stand-in"
# An agent that offers the ways of its first argument, and keeps who waits for the method "wait". With "login" it is its own command instead.
AGENT = """
import json, pathlib, sys, time
here = pathlib.Path(sys.argv[1])
if sys.argv[-1] in ("login", "refuse", "wait"):
    (here / "command").write_text(sys.argv[-1])
    if sys.argv[-1] == "wait": time.sleep(60)
    print("the page was closed")
    sys.exit(sys.argv[-1] == "refuse")
for line in sys.stdin:
    asked = json.loads(line)
    answer = {}
    if asked["method"] == "initialize":
        (here / "said").write_text(json.dumps(asked["params"]))
        answer = {"protocolVersion": 1, "authMethods": json.loads((here / "ways").read_text())}
    elif asked["method"] == "authenticate" and asked["params"]["methodId"] == "wait":
        (here / "waits").write_text("")
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": asked.get("id"), "result": answer}), flush=True)
"""


class SignInTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.here = Path(temp.name)
        (self.here / "agent.py").write_text(AGENT, encoding="utf-8")
        started = mock.patch.object(host, "launch", lambda name, settings: ([sys.executable, str(self.here / "agent.py"), str(self.here)], dict(os.environ)))
        for patched in (started, mock.patch.object(host, "_acp_settings", return_value={"argv": ["stand-in"]})):
            patched.start()
            self.addCleanup(patched.stop)

    def offers(self, *ways):
        (self.here / "ways").write_text(json.dumps(ways), encoding="utf-8")

    def stopped_while_it_waits(self, method, sign):
        ended = []

        def run():
            try:
                host.agent_sign_in(NAME, method)
            except ValueError as error:
                ended.append(error)

        waiting = threading.Thread(target=run)
        waiting.start()
        until = time.monotonic() + 30
        while not (self.here / sign).exists() and time.monotonic() < until:
            time.sleep(0.02)
        host.agent_sign_in_stop(NAME)
        waiting.join(20)
        self.assertFalse(waiting.is_alive())
        self.assertEqual(len(ended), 1)
        self.assertEqual(host._SIGNING, {})

    def test_a_way_that_takes_a_key_is_none_and_the_command_is_one_only_without_another(self):
        browser = {"id": "chat", "name": "ChatGPT"}
        command = {"id": "device", "name": "Device code", "type": "terminal", "args": ["login"]}
        self.offers(browser, command, {"id": "key", "name": "Use an API key"}, {"id": "g", "name": "Other", "_meta": {"gateway": {}}})
        self.assertEqual(host.agent_sign_in(NAME), [{"id": "chat", "name": "ChatGPT", "description": ""}])
        self.assertEqual(json.loads((self.here / "said").read_text())["clientCapabilities"], {"auth": {"terminal": True}})
        self.offers(command)
        self.assertEqual([way["id"] for way in host.agent_sign_in(NAME)], ["device"])

    def test_it_is_signed_in_to_by_its_answer_or_by_its_own_command(self):
        self.offers({"id": "chat", "name": "ChatGPT"})
        self.assertEqual(host.agent_sign_in(NAME, "chat"), {"signed_in": True, "method": "chat"})
        self.offers({"id": "device", "name": "Plan", "type": "terminal", "args": ["login"]})
        self.assertEqual(host.agent_sign_in(NAME, "device"), {"signed_in": True, "method": "device"})
        self.assertEqual((self.here / "command").read_text(), "login")
        self.offers({"id": "device", "name": "Plan", "type": "terminal", "args": ["refuse"]})
        with self.assertRaisesRegex(ValueError, "the page was closed"):
            host.agent_sign_in(NAME, "device")
        self.assertEqual(host._SIGNING, {})

    def test_one_that_waits_ends_when_its_user_goes_elsewhere(self):
        self.offers({"id": "wait", "name": "ChatGPT"})
        self.stopped_while_it_waits("wait", "waits")
        self.offers({"id": "device", "name": "Plan", "type": "terminal", "args": ["wait"]})
        self.stopped_while_it_waits("device", "command")
        host.agent_sign_in_stop(NAME)  # none waits: nothing happens


if __name__ == "__main__":
    unittest.main()
