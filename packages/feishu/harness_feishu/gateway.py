"""Official Feishu SDK event worker; the parent serves the Agent Space Protocol."""

import argparse
import json
import logging
import os
import re
import sys

from .transport import DOMAINS


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Feishu SDK WebSocket event worker")
    parser.add_argument("--app-id", required=True)
    parser.add_argument("--domain", choices=DOMAINS, default="feishu")
    args = parser.parse_args(argv)
    try:
        import lark_oapi as lark
    except ImportError:
        emit({"type": "error", "message": "Install the Feishu channel dependency: pip install lark-oapi==1.9.0"})
        return 1
    class SafeLog(logging.Filter):
        def filter(self, record):
            message = record.getMessage()
            secret = os.environ.get("HARNESS_FEISHU_APP_SECRET", "")
            if secret:
                message = message.replace(secret, "[redacted]")
            record.msg = re.sub(r"(?:https?|wss?)://\S+", "[connection URL]", message)
            record.args = ()
            return True

    # The SDK's default logger writes to stdout, which is our event protocol.
    # Keep diagnostic receipts on stderr through connection loss and reconnect.
    from lark_oapi.core.log import logger
    logger.handlers.clear()
    logger.propagate = False
    handler_log = logging.StreamHandler(sys.stderr)
    handler_log.addFilter(SafeLog())
    logger.addHandler(handler_log)

    def received(event):
        emit({"type": "event", "data": json.loads(lark.JSON.marshal(event))})

    handler = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(received).build()

    class Client(lark.ws.Client):
        # The pinned SDK has no initial-connect observer. These two lifecycle
        # hooks report established/lost connections, including reconnects.
        async def _connect(self):
            await super()._connect()
            emit({"type": "online", "online": True})

        async def _disconnect(self):
            emit({"type": "online", "online": False})
            await super()._disconnect()

    client = Client(args.app_id, os.environ.get("HARNESS_FEISHU_APP_SECRET", ""),
                    domain=DOMAINS[args.domain], event_handler=handler, log_level=lark.LogLevel.ERROR)
    try:
        client.start()
    except Exception as error:
        # SDK errors may contain connection URLs. Keep credentials and those URLs
        # out of the parent's structured output.
        emit({"type": "error", "message": f"Feishu WebSocket connection failed ({type(error).__name__})"})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
