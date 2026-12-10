"""Offline SDK-worker contracts, including the SDK's stdout logging behavior."""

from __future__ import annotations

import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import logging
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "src"), str(Path(__file__).resolve().parents[1])]

from harness_feishu import gateway


class Gateway(unittest.TestCase):
    def invoke(self, *, failure=None):
        """Model the pinned SDK's logger and client without importing its dependency."""
        output, errors = io.StringIO(), io.StringIO()
        logger = logging.getLogger("Lark")
        saved = (logger.handlers[:], logger.filters[:], logger.level, logger.propagate)
        logger.handlers = [logging.StreamHandler(output)]
        logger.filters = []
        logger.setLevel(logging.ERROR)
        logger.propagate = False
        secret = "fixture-app-secret"
        connection_url = "wss://events.example.invalid/ws?ticket=fixture-connection-token"
        event = {"schema": "2.0", "header": {"event_type": "im.message.receive_v1", "event_id": "ev_fixture"},
                 "event": {"sender": {"sender_type": "user", "sender_id": {"open_id": "ou_person"}},
                           "message": {"message_id": "om_fixture", "chat_id": "oc_fixture", "chat_type": "group",
                                       "message_type": "text", "content": json.dumps({"text": "你好"})}}}
        calls = []

        class Builder:
            def register_p2_im_message_receive_v1(self, callback):
                self.callback = callback
                return self

            def build(self):
                return self.callback

        class SDKClient:
            def __init__(self, app_id, app_secret, *, domain, event_handler, log_level):
                calls.append(("init", app_id, app_secret, domain, log_level))
                self.callback = event_handler

            async def _connect(self):
                calls.append(("connect",))

            async def _disconnect(self):
                calls.append(("disconnect",))

            def start(self):
                if failure:
                    raise failure

                async def lifecycle():
                    await self._connect()
                    self.callback(event)
                    # The real SDK logs a transport error before reconnecting.
                    logger.error("connection lost: %s %s", secret, connection_url)
                    await self._disconnect()
                    await self._connect()

                asyncio.run(lifecycle())

        sdk = ModuleType("lark_oapi")
        sdk.EventDispatcherHandler = SimpleNamespace(builder=lambda *args: Builder())
        sdk.ws = SimpleNamespace(Client=SDKClient)
        sdk.LogLevel = SimpleNamespace(ERROR=logging.ERROR)
        sdk.JSON = SimpleNamespace(marshal=json.dumps)
        core = ModuleType("lark_oapi.core")
        log = ModuleType("lark_oapi.core.log")
        log.logger = logger
        core.log = log
        sdk.core = core
        modules = {"lark_oapi": sdk, "lark_oapi.core": core, "lark_oapi.core.log": log}
        try:
            with patch.dict(sys.modules, modules), patch.dict(os.environ, {"HARNESS_FEISHU_APP_SECRET": secret}), \
                    redirect_stdout(output), redirect_stderr(errors):
                status = gateway.main(["--app-id", "cli_fixture", "--domain", "lark"])
        finally:
            logger.handlers, logger.filters, logger.level, logger.propagate = saved
        return status, output.getvalue(), errors.getvalue(), calls, event, secret, connection_url

    def test_sdk_errors_keep_stdout_json_and_do_not_expose_credentials(self):
        status, output, errors, calls, event, secret, connection_url = self.invoke()
        self.assertEqual(status, 0)
        envelopes = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(envelopes, [{"type": "online", "online": True}, {"type": "event", "data": event},
                                     {"type": "online", "online": False}, {"type": "online", "online": True}])
        self.assertEqual(calls[0][1:4], ("cli_fixture", secret, "https://open.larksuite.com"))
        self.assertEqual([item[0] for item in calls[1:]], ["connect", "disconnect", "connect"])
        self.assertIn("connection lost", errors)
        for sensitive in (secret, connection_url, "fixture-connection-token"):
            self.assertNotIn(sensitive, output + errors)

    def test_connection_failure_is_a_sanitized_protocol_error(self):
        status, output, errors, *_ = self.invoke(failure=ValueError("fixture-app-secret wss://private.invalid/token"))
        self.assertEqual(status, 1)
        envelope = json.loads(output)
        self.assertEqual(envelope["type"], "error")
        self.assertIn("ValueError", envelope["message"])
        self.assertNotIn("fixture-app-secret", output + errors)
        self.assertNotIn("wss://private.invalid", output + errors)


if __name__ == "__main__":
    unittest.main()
