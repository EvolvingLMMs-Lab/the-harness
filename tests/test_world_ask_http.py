"""How a model that is asked over HTTP is asked in a wake of the Agent (harness_agent.runtime.world_ask). The transport is a stand-in."""

from __future__ import annotations

import base64
import json
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
for _sub in ("src", "packages/agent", "packages/documents", "tests"):
    if str(REPO / _sub) not in sys.path:
        sys.path.insert(0, str(REPO / _sub))

import harness_documents
import test_world_agent_tick
from harness.sdk import chat_model
from harness_agent.world import blocks
from harness_agent.agent.context import came_of
from harness_agent.app import exchanged, natives
from harness_agent.runtime.world_ask import CALL, ask_of, told
from harness_agent.world import Call
from harness_documents import Extracted
from test_world_agent_tick import FIRST
from test_world_contents import Store
from test_world_agent_wake import ADA, BOB, WakeCase, call, calls_in

SETTINGS = {"backend": "openai_chat", "base_url": "https://api.example.com/v1", "model": "m", "retries": 0}
USED = {"prompt_tokens": 100, "completion_tokens": 7, "cost": 0.02}


def texts(content):
    """The texts of content blocks, which are nothing else."""
    assert {one["type"] for one in content} == {"text"}, content
    return [one["text"] for one in content]


def says(*calls, text=""):
    """The body of a reply that asks for these: a call of the Agent, or the arguments as they are written."""
    asked = [{"id": f"t{number}", "type": "function", "function": {"name": CALL, "arguments": one if isinstance(one, str) else json.dumps(one)}}
             for number, one in enumerate(calls)]
    return {"choices": [{"message": {"content": text, **({"tool_calls": asked} if asked else {})}}], "usage": USED}


class Transport:
    """In place of the network: `answer(number, payload, cancellation)` gives the body."""

    cancellable = True

    def __init__(self, answer):
        self.answer, self.sent, self.lock = answer, [], threading.Lock()

    def __call__(self, _url, _headers, payload, _timeout, *, cancellation=None):
        with self.lock:
            self.sent.append(payload)
            number = len(self.sent)
        return self.answer(number, payload, cancellation)


class HttpCase(WakeCase):
    def asks(self, answer, **settings):
        """The Agent is asked over this transport."""
        self.transport, self.charged, self.given = Transport(answer), [], []
        self.chat = chat_model(SETTINGS | settings)
        self.chat.transport = self.transport
        ask = ask_of(self.chat, self.model, lambda *kept: self.charged.append(kept), folder=self.base, at_once=None)

        def noted(context, **functions):
            self.given.append(context)
            return ask(context, **functions)

        self.go._ask = noted

    def one_after_another(self, *bodies):
        self.asks(lambda number, _payload, _cancellation: bodies[number - 1])

    def wake(self):
        """A message has come and its wake has ended."""
        self.message()
        self.settled()
        return self.ended[-1]


class RequestTests(HttpCase):
    def test_a_call_and_what_came_of_it(self):
        self.one_after_another(says(call("/App/chat", "send", participant=ADA, content={"text": "hello"})), says(text="done"))
        wake = self.wake()
        first, second = self.transport.sent
        for payload, context in zip((first, second), self.given, strict=True):
            [message], [tool] = payload["messages"], payload["tools"]  # and so no system prompt
            self.assertEqual((message["role"], message["content"]), ("user", "\n\n".join(texts(told(context)))))
            self.assertEqual((tool["type"], tool["function"]["name"], sorted(tool["function"]["parameters"]["properties"])),
                             ("function", "call", ["arguments", "path", "program"]))
        self.assertEqual(texts(told(self.given[0])), [one["text"] for one in self.given[0]])
        [entry] = calls_in(self.given[1])
        self.assertEqual(json.loads(texts(told(self.given[1]))[-1]), {name: value for name, value in entry.items() if name != "from"})
        self.assertTrue(texts(told(self.given[1]))[-1].endswith(came_of(entry)[1:]))
        self.assertTrue(second["messages"][0]["content"].startswith(first["messages"][0]["content"]))
        self.assertEqual((entry["result"], self.texts()), ("/App/chat/test:ada/2", ["hi", "hello"]))
        [sent] = self.w.executions(object=self.w.resolve("/App/chat"), program="send")
        self.assertEqual((sent.cause.object, sent.cause.number), (self.agent, wake.execution.number))
        self.assertIsInstance(sent.cause, Call)
        self.assertEqual((wake.ended, self.contexts()), ("done", {}))

    def test_a_call_that_cannot_be_read_is_told_and_the_wake_goes_on(self):
        self.one_after_another(says('{"path": "/App/pro', call("/App/probe", "ok", n=1), "[1]"), says())
        wake = self.wake()
        torn, good, no_object = calls_in(self.given[1])
        self.assertEqual((torn["arguments"], no_object["arguments"], good["program"]), ('{"path": "/App/pro', "[1]", "ok"))
        self.assertIn("no JSON", torn["failed"])
        self.assertIn("no JSON object", no_object["failed"])
        self.assertEqual((self.log(), wake.ended, len(wake.calls)), ([1], "done", 3))
        body = says(call("/App/probe", "ok", n=2))
        body["choices"][0]["message"]["tool_calls"][0]["function"]["name"] = "python"
        self.one_after_another(body, says())
        self.wake()
        self.assertIn("no tool 'python'", calls_in(self.given[1])[0]["failed"])
        self.assertEqual(self.log(), [1])

    def test_text_alone_ends_the_wake(self):
        self.one_after_another(says(text="hello Ada"))
        wake = self.wake()
        self.assertEqual((len(self.transport.sent), wake.ended, wake.calls, wake.changed, self.texts(), self.contexts()), (1, "done", [], [], ["hi"], {}))
        self.assertFalse(any(b"hello Ada" in file.read_bytes() for file in (self.base / "world").rglob("*") if file.is_file()))

    def test_what_it_used(self):
        self.model.change(limit=30)
        used, take = [], self.model._take
        self.model._take = lambda execution, usage, finished: (used.append((usage, finished)), take(execution, usage, finished))[1]
        self.one_after_another(says(text="done"))
        self.wake()
        [(usage, finished)] = used
        self.assertEqual((usage["cost_usd"], usage["input_tokens"], usage["output_tokens"], finished), (0.02, 100, 7, True))
        [(chat, charged)] = self.charged
        self.assertIs(chat, self.chat)
        self.assertEqual((charged["cost_usd"], charged["input_tokens"], charged["output_tokens"]), (0.02, 100, 7))
        self.assertIn("seconds", charged)

    def recorded(self, wake):
        return self.content(wake.record)["result"].get("used")

    def test_the_record_of_a_wake_says_how_many_tokens_it_used(self):
        """Of all its requests, and which part of the window of the model the last one took."""
        first, second = says(call("/App/probe", "ok", n=1)), says()
        first["usage"] = USED | {"prompt_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 10}}
        second["usage"] = {"prompt_tokens": 390, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 100}}
        self.asks(lambda number, _payload, _cancellation: (first, second)[number - 1], context_window=1000)
        used = {"input_tokens": 490, "cached_tokens": 140, "cache_write_tokens": 10, "output_tokens": 17, "context_tokens": 400, "context_window": 1000, "context_share": 0.4}
        wake = self.wake()
        self.assertEqual((self.recorded(wake), wake.used()), (used, used))
        self.assertNotIn("used", self.content("/Agent"))
        self.one_after_another(says() | {"usage": {"prompt_tokens": 50, "completion_tokens": 0, "context_window": 200}})  # the provider says how large it is
        self.assertEqual(self.recorded(self.wake()), {"input_tokens": 50, "output_tokens": 0, "context_tokens": 50, "context_window": 200, "context_share": 0.25})
        self.one_after_another(says())
        self.assertEqual(self.recorded(self.wake()), {"input_tokens": 100, "output_tokens": 7, "context_tokens": 107})  # nobody knows how large it is
        self.one_after_another({name: value for name, value in says().items() if name != "usage"})
        self.assertIsNone(self.recorded(self.wake()))  # and nothing at all is said

    def test_what_a_wake_used_that_was_cut_short(self):
        def fails(number, _payload, _cancellation):
            if number == 1:
                return says(call("/App/probe", "ok", n=1))
            raise RuntimeError("the line was cut")

        used = {"input_tokens": 100, "output_tokens": 7, "context_tokens": 107}
        self.asks(fails)
        wake = self.wake()
        self.assertEqual((wake.ended, self.recorded(wake)), ("failed", used))

        reached = threading.Event()

        def waits(number, _payload, cancellation):
            if number == 1:
                return says(call("/App/probe", "ok", n=2))
            reached.set()
            cancellation.event.wait(30)
            cancellation.check()

        for closed in (False, True):
            with self.subTest(closed=closed):
                reached.clear()
                self.asks(waits)
                self.message()
                self.assertTrue(reached.wait(20))
                [wake], before = self.go.wakes, self.go
                if closed:  # it is known from what the world has when it is opened again
                    self.open()
                    self.w.begin()
                    self.assertTrue(before.wait(wake, 30))
                else:
                    self.go.stop(wake)
                self.settled()
                self.assertEqual((self.content(wake.record)["result"]["ended"], self.recorded(wake)), ("interrupted" if closed else "stopped", used))
                self.assertNotIn("used", self.content("/Agent"))

    def test_a_model_that_takes_no_tools(self):
        self.asks(lambda *_: says(), tool_calling="text")
        [woken] = self.message().result["triggered"]
        self.settled()
        self.assertIn("to take no tools", woken["reason"])
        self.assertEqual((woken["result"], self.transport.sent, self.contexts(), self.w.unfinished()), ("failure", [], {}, []))

    def test_the_responses_api_is_given_the_same(self):
        self.asks(lambda *_: {"output": [{"type": "message", "content": [{"type": "output_text", "text": "done"}]}], "status": "completed"},
                  backend="openai_responses")
        self.assertEqual(self.wake().ended, "done")
        [payload] = self.transport.sent
        self.assertNotIn("instructions", payload)
        [message] = payload["input"]
        self.assertEqual([part["text"] for part in message["content"]], texts(told(self.given[0])))


class ContentTests(HttpCase):
    """What a model that is asked over HTTP is given of contents: what is recorded of it."""

    PNG, PDF = b"\x89PNG\r\n\x1a\n" + bytes(range(256)), b"%PDF-1.7\n" + bytes(range(256))

    def open(self, go_on=None):
        files = Store()
        with mock.patch.object(test_world_agent_tick, "natives", lambda components: natives(components, files)):
            super().open(go_on)

    def comes(self, **settings):
        """A picture, a text and a PDF have come. Gives the parts of the message that the model was sent."""
        self.asks(lambda number, _payload, _cancellation: says(*[call("/App/probe", "ok", n=1)] * (number == 1)), **settings)
        began = []
        found = Extracted([blocks.text("read out of it"), {"type": "resource", "resource": {"uri": "x", "text": "its text"}}])

        def reads(*_, **__):
            began.append(len(self.model._shared.running))  # nobody waits for it any more
            return found

        content = {"blocks": [blocks.of_bytes(self.PNG, "cat.png", "x:"), blocks.of_bytes(b"tea", "a.txt", "x:"), blocks.of_bytes(self.PDF, "plan.pdf", "x:")]}
        with mock.patch.object(harness_documents, "extract", reads):
            self.tick_of(self.w.event_occurred("external event", exchanged("chat", "message", participant=ADA, content=content)))
            self.settled()
        self.assertEqual(self.ended[-1].ended, "done")
        self.assertIn(began, ([1], []))
        parts = self.transport.sent[0].get("messages", self.transport.sent[0].get("input"))[0]["content"]
        return parts if isinstance(parts, list) else [{"type": "text", "text": parts}]

    def test_a_picture_only_if_it_is_recorded_that_the_model_reads_images(self):
        coded = base64.b64encode(self.PNG).decode()
        for images in (None, False):
            with self.subTest(images):
                shown = json.dumps(self.comes(**({} if images is None else {"images": images})))
                self.assertEqual([part in shown for part in (coded, "does not take", 'The content of \\"a.txt\\"', "its text")], [False, True, True, True])
        parts = self.comes(images=True)
        self.assertEqual([one["image_url"]["url"] for one in parts if one["type"] == "image_url"], [f"data:image/png;base64,{coded}"])
        self.assertNotIn("does not take", json.dumps(parts))

    def test_a_pdf_at_openai_itself(self):
        coded = "data:application/pdf;base64," + base64.b64encode(self.PDF).decode()
        parts = self.comes(images=True, base_url="https://api.openai.com/v1")
        self.assertEqual([one["file"] for one in parts if one["type"] == "file"], [{"filename": "plan.pdf", "file_data": coded}])
        chat = chat_model(SETTINGS | {"backend": "openai_responses", "base_url": "https://api.openai.com/v1", "images": True})
        part = {"type": "input_file", "filename": "plan.pdf", "file_data": coded}
        payload = chat.payload("", [{"role": "user", "content": [part, {"type": "input_image", "image_url": "data:x"}]}])
        self.assertEqual(payload["input"][0]["content"], [part, {"type": "input_image", "image_url": "data:x"}])

    def test_a_reply_with_something_that_is_no_text(self):
        body = says()
        body["choices"][0]["message"]["images"] = [{"type": "image_url", "image_url": {"url": "data:x"}}]
        self.one_after_another(body)
        self.assertTrue(self.wake().said)


class EndTests(HttpCase):
    def held(self):
        """The model does not answer; the event is set when it was asked."""
        asked = threading.Event()

        def answer(_number, _payload, cancellation):
            asked.set()
            cancellation.event.wait(20)
            self.cancelled = cancellation.event.is_set()
            cancellation.check()

        self.asks(answer)
        return asked

    def test_no_request_without_quota(self):
        self.asks(lambda *_: says())
        self.model.change(limit=6)
        self.model.report(self.model.begin(None), {"cost_usd": 50.0}, finished=True)
        [woken] = self.message().result["triggered"]
        self.assertEqual((woken["result"], self.transport.sent, self.charged, self.ended), ("failure", [], [], []))

    def test_a_request_is_stopped(self):
        for stop in (self.go.stop, lambda wake: self.model.stop(wake.model_execution)):
            asked = self.held()
            self.message()
            self.assertTrue(asked.wait(20))
            stop(self.go.wakes[0])
            self.settled()
            self.assertEqual((self.ended[-1].ended, self.cancelled, len(self.transport.sent), self.contexts()), ("stopped", True, 1, {}))
            self.assertEqual(self.model._shared.running, [])

    def test_a_request_that_failed_is_not_sent_again_after_a_stop(self):
        asked = threading.Event()

        def answer(_number, _payload, _cancellation):
            asked.set()
            raise RuntimeError("Provider HTTP 503: busy")

        self.asks(answer, retries=5)
        self.message()
        self.assertTrue(asked.wait(20))
        [wake] = self.go.wakes
        while not wake.model_execution.finished:  # it waits before it sends the request again
            threading.Event().wait(0.01)
        self.go.stop(wake)
        self.assertTrue(self.go.wait(wake, 3))
        self.assertEqual((wake.ended, len(self.transport.sent)), ("stopped", 1))

    def test_a_request_that_fails(self):
        def answer(*_):
            raise RuntimeError("Provider HTTP 401: no key")

        self.asks(answer)
        wake = self.wake()
        [record] = self.w.executions(wake.execution.number - 1, limit=1)
        self.assertEqual((record.result["ended"], self.contexts(), self.charged), ("failed", {}, []))
        self.assertIn("Provider HTTP 401: no key", record.result["reason"])

    def served(self, answer, **settings):
        """The Agent is asked over the network, at a server here: `answer(handler)` is what that does with a request. Gives the event that is set when there was one."""
        asked = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["content-length"]))
                asked.set()
                self.close_connection = True
                answer(self)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.reached(server.server_address[1], **settings)
        return asked

    def reached(self, port, **settings):
        chat = chat_model(SETTINGS | {"base_url": f"http://127.0.0.1:{port}/v1"} | settings)
        self.go._ask = ask_of(chat, self.model, lambda *_: None, folder=self.base, at_once=None)

    @staticmethod
    def begins_to_answer(handler, *lines):
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.end_headers()
        for line in lines:
            handler.wfile.write(f"data: {json.dumps(line)}\n\n".encode())
        handler.wfile.flush()

    def test_it_ends_before_the_model_was_done(self):
        """Whether anything came back or not, and however it ends, a node grows that wakes the model again."""
        release = threading.Event()
        self.addCleanup(release.set)
        half = {"choices": [{"delta": {"content": "I will"}}]}
        ends = {"cut off": lambda _handler: None, "cut off as it began": lambda handler: self.begins_to_answer(handler), "cut off after half a text": lambda handler: self.begins_to_answer(handler, half),
                "no answer in time from behind it": lambda handler: handler.send_error(504), "stopped": lambda _handler: release.wait(30), "closed": lambda _handler: release.wait(30)}
        for how, answer in ends.items():
            for stream in (True, False):
                with self.subTest(how, stream=stream):
                    asked, there = self.served(answer, stream=stream), set(self.names(FIRST))
                    self.message()
                    self.assertTrue(asked.wait(20))
                    if how == "stopped":
                        self.go.stop(self.go.wakes[0])
                    elif how == "closed":
                        [wake], before = self.go.wakes, self.go
                        self.open()
                        self.w.begin()
                        self.assertTrue(before.wait(wake, 30))
                    self.settled()
                    result = self.content(self.last_record())["result"]
                    self.assertEqual((result["ended"], result["executed"], result["due"], result["calls"]), ({"stopped": "stopped", "closed": "interrupted"}.get(how, "failed"), True, True, []))
                    [grown] = set(self.names(FIRST)) - there
                    self.assertEqual((self.content(f"{FIRST}/{grown}")["action"]["kind"], self.content(f"{FIRST}/{grown}")["condition"][1]["item"]["what"]), ("nothing", "clock"))
                    self.do("/Agent/behavior_tree", "remove", node=f"{FIRST}/{grown}")

    def last_record(self):
        return max((f"/Agent/memory/{name}" for name in self.names("/Agent/memory")), key=lambda path: int(path.rpartition("/")[2]))

    def test_the_model_did_not_begin(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            nobody = free.getsockname()[1]
        for how, reach, reason in (("refused", lambda: self.served(lambda handler: handler.send_error(401)), "HTTP 401"),
                                   ("busy", lambda: self.served(lambda handler: handler.send_error(503)), "HTTP 503"), ("not there", lambda: self.reached(nobody), "request failed")):
            with self.subTest(how):
                reach()
                there = self.names(FIRST)
                wake = self.wake()
                result = self.content(wake.record)["result"]
                self.assertEqual((result["ended"], result["executed"], "due" in result, wake.grown, self.names(FIRST)), ("not begun", False, False, [], there))
                self.assertIn(reason, result["reason"])
                self.assertEqual(self.content("/Agent")["executed"], [])

    def test_two_wakes_at_once(self):
        both = threading.Barrier(2, timeout=20)
        self.asks(lambda number, _payload, _cancellation: (both.wait(), says())[1])
        self.message("one")
        self.message("two", BOB)
        self.settled()
        one, two = (payload["messages"][0]["content"] for payload in self.transport.sent)
        self.assertEqual(sorted(("test:ada" in text, "test:bob" in text) for text in (one.partition("What caused")[2], two.partition("What caused")[2])), [(False, True), (True, False)])


del WakeCase, HttpCase
if __name__ == "__main__":
    unittest.main()
