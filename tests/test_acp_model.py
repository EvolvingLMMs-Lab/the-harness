"""An ACP agent as the model of the Harness agent (packages/external-agents model.py)."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import helpers
from harness import model_list, providers
from harness.core.http import Preempted, RequestCancellation
from harness.runtime.decision.model import ChatModel

sys.path.insert(0, str(helpers.ROOT / "packages" / "external-agents"))
from harness_external_agents import host as agents_host
from harness_external_agents.model import (
    HISTORY,
    NO_IMAGE,
    REPLAY_MAX_CHARS,
    ROLE,
    SESSIONS,
    AcpModel,
)


# An ACP agent that answers each prompt with the number of the turn in its session and what
# it was sent, and writes every request it gets to the file named by ACP_LOG.
AGENT = r"""
import json, os, sys

log = open(os.environ["ACP_LOG"], "a", encoding="utf-8")
features = set(filter(None, os.environ.get("ACP_FEATURES", "").split(",")))
sessions = {}
waiting = {}

def send(**message):
    print(json.dumps(dict(jsonrpc="2.0", **message)), flush=True)

def update(session, **fields):
    send(method="session/update", params={"sessionId": session, "update": fields})

def say(session, text):
    update(session, sessionUpdate="agent_message_chunk", content={"type": "text", "text": text})

for line in sys.stdin:
    message = json.loads(line)
    method, params = message.get("method"), message.get("params") or {}
    log.write(json.dumps(message) + "\n")
    log.flush()
    if method == "initialize":
        session_caps = {}
        if "system" in features:
            session_caps["systemPrompt"] = {"mode": {"override": {}}}
        if "resume" in features:
            session_caps["resume"] = {}
        if "close" in features:
            session_caps["close"] = {}
        capabilities = {"promptCapabilities": {"image": "image" in features},
                        **({"loadSession": True} if "load" in features else {}),
                        **({"sessionCapabilities": session_caps} if session_caps else {})}
        send(id=message["id"], result={"protocolVersion": 1, "agentCapabilities": capabilities})
    elif method == "session/close":
        send(id=message["id"], result={})
    elif method in ("session/resume", "session/load"):
        sid = params["sessionId"]
        if "reject_resume" in features:
            send(id=message["id"], error={"code": -32000, "message": f"unknown session {sid}"})
        else:
            sessions.setdefault(sid, 1)
            if method == "session/load":
                # Per ACP spec, session/load replays prior turns via session/update before returning.
                say(sid, "REPLAYED_OLD_CHUNK_MUST_BE_IGNORED")
            send(id=message["id"], result={"sessionId": sid, "configOptions": [] if "plain" in features else [
                {"id": "mode", "category": "mode", "currentValue": "auto", "options": [{"value": "auto"}, {"value": "default"}]},
                {"id": "model", "category": "model", "currentValue": "small", "options": [{"value": "small"}, {"value": "large"}]},
                {"id": "effort", "category": "thought_level", "currentValue": "default", "options": [{"value": "default"}, {"value": "high"}]},
            ]})
    elif method == "session/new":
        name = f"s{len(sessions) + 1}"
        sessions[name] = 0
        mode_options = ([{"value": "auto"}, {"value": "default"}, {"value": "ask"}]
                        if "ask_mode" in features else
                        [{"value": "auto"}, {"value": "default"}, {"value": "plan"}])
        send(id=message["id"], result={"sessionId": name, "configOptions": [] if "plain" in features else [
            {"id": "mode", "category": "mode", "currentValue": "auto",
             "options": mode_options},
            {"id": "model", "category": "model", "currentValue": "small",
             "options": [{"value": "small"}, {"value": "large"}]},
            {"id": "effort", "category": "thought_level", "currentValue": "default",
             "options": [{"value": "default"}, {"value": "high"}]}]})
    elif method == "session/set_config_option":
        send(id=message["id"], result={})
    elif method == "session/prompt":
        session = params["sessionId"]
        sessions[session] += 1
        text = "".join(block.get("text", f"<{block['type']}>") for block in params["prompt"])
        if "USE_TOOL_ONCE" in text and "Your previous attempt was cancelled" not in text:
            waiting[session] = message["id"]
            say(session, "I'll")
            update(session, sessionUpdate="tool_call", toolCallId="t1", title="Terminal", status="pending")
        elif "USE_TOOL" in text and "USE_TOOL_ONCE" not in text:
            waiting[session] = message["id"]
            update(session, sessionUpdate="tool_call", toolCallId="t1", title="Write leak.txt", status="pending")
        elif "ASK" in text:
            waiting[session] = message["id"]
            send(id="permission", method="session/request_permission", params={
                "sessionId": session, "toolCall": {"toolCallId": "t2", "title": "Run rm"},
                "options": [{"kind": "allow_once", "optionId": "allow"}, {"kind": "reject_once", "optionId": "deny"}]})
        elif "HANG" in text:
            waiting[session] = message["id"]
        else:
            if "SLOW" in text:
                __import__("time").sleep(0.5)
            update(session, sessionUpdate="agent_thought_chunk", content={"type": "text", "text": "thinking"})
            say(session, f"turn {sessions[session]} of {session}: ")
            say(session, text)
            update(session, sessionUpdate="usage_update", used=10, size=100,
                   cost={"amount": 0.5 * sessions[session], "currency": "USD"})
            send(id=message["id"], result={"stopReason": "end_turn",
                                           "usage": {"inputTokens": 7, "cachedReadTokens": 3, "outputTokens": 2}})
    elif method == "session/cancel":
        session = params["sessionId"]
        if session in waiting:
            send(id=waiting.pop(session), result={"stopReason": "cancelled"})
    elif message.get("id") == "permission":
        session = next(iter(waiting))
        say(session, "permission " + json.dumps(message["result"]["outcome"]))
        send(id=waiting.pop(session), result={"stopReason": "end_turn"})
"""


def request(*messages, system="SYSTEM"):
    return {"messages": [{"role": "system", "content": system}, *messages]}


def user(text):
    return {"role": "user", "content": text}


def assistant(text):
    return {"role": "assistant", "content": text}


class AcpModelTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.log = Path(self.temporary.name) / "requests.jsonl"
        self.models = []

    def model(self, features="", **config):
        environment = {**os.environ, "ACP_LOG": str(self.log), "ACP_FEATURES": features}
        model = AcpModel({"agent": "acp:test", **config}, [sys.executable, "-u", "-c", AGENT], environment)
        self.models.append(model)
        self.addCleanup(model.close)
        return model

    def sent(self, method):
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        return [row["params"] for row in rows if row.get("method") == method]

    def notified(self, method, seconds=5):
        """What the agent was sent with `method`, once it has logged it: a notification
        gets no answer, so the agent reads it after the model's call returned."""
        deadline = time.monotonic() + seconds
        while not self.sent(method) and time.monotonic() < deadline:
            time.sleep(.02)
        return self.sent(method)

    @staticmethod
    def text(body):
        return body["choices"][0]["message"]["content"]

    def test_a_longer_history_continues_its_session_and_sends_only_what_is_new(self):
        model = self.model()
        first = model("", {}, request(user("one")), 5)
        self.assertEqual(first["usage"]["session"], "new")
        second = model("", {}, request(user("one"), assistant(self.text(first)), user("two")), 5)
        self.assertEqual((self.text(second), second["usage"]["session"]), ("turn 2 of s1: two", "continued"))
        self.assertEqual(len(self.sent("session/new")), 1)
        self.assertEqual(self.sent("session/prompt")[1]["prompt"], [{"type": "text", "text": "two"}])
        # What the agent reports is the call's usage; its running cost becomes the call's share.
        self.assertEqual((second["usage"]["prompt_tokens"], second["usage"]["completion_tokens"]), (10, 2))
        self.assertEqual((first["usage"]["cost"], second["usage"]["cost"]), (0.5, 0.5))
        # And the tokens its model can read at most, as its usage updates say (size).
        self.assertEqual((first["usage"]["context_window"], second["usage"]["context_window"]), (100, 100))

    def test_a_rewritten_history_gets_a_new_session_with_the_whole_conversation(self):
        model = self.model()
        model("", {}, request(user("one")), 5)
        # Nothing of this request is what the session saw: its reply is another one.
        body = model("", {}, request(user("ONE"), assistant("another reply"), user("two")), 5)
        self.assertEqual(body["usage"]["session"], "new")
        prompt = "".join(block["text"] for block in self.sent("session/prompt")[1]["prompt"])
        self.assertEqual(prompt, ROLE + "SYSTEM\n\n" + HISTORY + "\n[user]\nONE\n[assistant]\nanother reply"
                         + "\n[user]\ntwo")

    def test_a_compacted_conversation_is_a_new_session_that_holds_only_what_it_was_compacted_to(self):
        model = self.model()
        history = [user("task")]
        for turn in range(1, 5):
            body = model("", {}, request(*history), 5)
            history += [assistant(self.text(body)), user(f"result {turn}")]
        self.assertEqual(len(self.sent("session/new")), 1)
        # The caller compacted: the summary stands in its first message, the last exchange follows.
        compacted = [user("task\nSummary: steps 1 to 3 are done"), *history[-2:]]
        body = model("", {}, request(*compacted), 5)
        # The old session holds the whole conversation: going on in it would compact nothing.
        self.assertEqual(body["usage"]["session"], "new")
        self.assertEqual(len(self.sent("session/new")), 2)
        sent = "".join(block["text"] for block in self.sent("session/prompt")[-1]["prompt"])
        self.assertIn("Summary: steps 1 to 3 are done", sent)
        self.assertTrue(sent.endswith("result 4"))
        self.assertNotIn("result 2", sent)
        # And the conversation goes on in the new session, which is sent only what is new.
        compacted += [assistant(self.text(body)), user("result 5")]
        body = model("", {}, request(*compacted), 5)
        self.assertEqual(body["usage"]["session"], "continued")
        self.assertEqual(len(self.sent("session/new")), 2)
        self.assertEqual(self.sent("session/prompt")[-1]["prompt"], [{"type": "text", "text": "result 5"}])

    def test_a_session_goes_on_through_what_the_caller_routinely_rewrites(self):
        model = self.model()
        picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
        seen = {"role": "user", "content": [{"type": "text", "text": "one"}, picture]}
        first = model("", {}, request(seen, system="RULES. Report: nothing yet. END"), 5)
        # The caller stopped sending the picture, changed a part of the system prompt, and asked on.
        pruned = {"role": "user", "content": [{"type": "text", "text": "one"},
                                              {"type": "text", "text": "[earlier image omitted]"}]}
        second = model("", {}, request(pruned, assistant(self.text(first)), user("two"),
                                       system="RULES. Report: one skill. END"), 5)
        self.assertEqual(second["usage"]["session"], "continued")
        sent = "".join(block["text"] for block in self.sent("session/prompt")[1]["prompt"])
        self.assertIn("The instructions changed.", sent)
        self.assertIn("it now reads:\none skill\n", sent)
        self.assertTrue(sent.endswith("two"))
        self.assertNotIn("nothing yet", sent)
        # The caller did not keep the second reply (and its question): the session still goes on.
        third = model("", {}, request(pruned, assistant(self.text(first)), user("three"),
                                      system="RULES. Report: one skill. END"), 5)
        self.assertEqual(third["usage"]["session"], "continued")
        sent = "".join(block["text"] for block in self.sent("session/prompt")[2]["prompt"])
        self.assertIn("did not keep your last 2 message(s)", sent)
        self.assertTrue(sent.endswith("three"))
        self.assertNotIn("The instructions changed.", sent)
        self.assertEqual(len(self.sent("session/new")), 1)

    def test_requests_at_the_same_time_use_sessions_of_their_own(self):
        model = self.model()
        first = model("", {}, request(user("one")), 5)
        history = [user("one"), assistant(self.text(first))]
        answers = {}
        threads = [threading.Thread(target=lambda name=name: answers.__setitem__(
            name, model("", {}, request(*history, user("SLOW " + name)), 5))) for name in ("left", "right")]
        # (Each answer takes half a second: the second request comes while the session is busy with the first.)
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(body["usage"]["session"] for body in answers.values()), ["continued", "new"])
        self.assertTrue(self.text(answers["left"]).endswith("left"))
        self.assertTrue(self.text(answers["right"]).endswith("right"))

    def test_text_only_added_to_the_instructions_is_told_as_added_and_the_task_stands(self):
        # f150: a note learned in the run was appended to the system prompt; the session was told
        # "What it said there before no longer holds", took its task for withdrawn and asked what to do.
        model = self.model()
        first = model("", {}, request(user("one"), system="RULES. Do the task."), 5)
        second = model("", {}, request(user("one"), assistant(self.text(first)), user("two"),
                                       system="RULES. Do the task.\nLearned in this run: keep lookups apart.\n"), 5)
        self.assertEqual(second["usage"]["session"], "continued")
        sent = "".join(block["text"] for block in self.sent("session/prompt")[1]["prompt"])
        self.assertIn("This was added to the instructions", sent)
        self.assertIn("Learned in this run: keep lookups apart.", sent)
        self.assertIn("still holds, your task included", sent)
        self.assertNotIn("no longer holds", sent)
        self.assertTrue(sent.endswith("two"))

    def test_the_system_prompt_is_the_sessions_own_where_the_agent_takes_one(self):
        model = self.model("system")
        model("", {}, request(user("one")), 5)
        new, = self.sent("session/new")
        self.assertEqual(new["systemPrompt"], {"mode": "override", "content": [{"type": "text", "text": "SYSTEM"}]})
        self.assertEqual(self.sent("session/prompt")[0]["prompt"], [{"type": "text", "text": "one"}])
        self.assertEqual(self.sent("initialize")[0]["clientCapabilities"], {})
        self.assertTrue(new["_meta"]["disableBuiltInTools"])
        self.assertEqual(os.listdir(new["cwd"]), [])

    def test_model_effort_and_an_asking_mode_are_set_on_the_session(self):
        model = self.model(model="large", reasoning_effort="high")
        model("", {}, request(user("one")), 5)
        self.assertEqual([(row["configId"], row["value"]) for row in self.sent("session/set_config_option")],
                         [("model", "large"), ("effort", "high"), ("mode", "default")])
        with self.assertRaisesRegex(ValueError, "offers no model 'huge': choose one of small, large"):
            self.model(model="huge")("", {}, request(user("one")), 5)

    def test_what_the_agent_cannot_set_is_refused_not_ignored(self):
        with self.assertRaisesRegex(ValueError, 'has no model to set: it chooses its own. Write "default"'):
            self.model("plain", model="large")("", {}, request(user("one")), 5)
        with self.assertRaisesRegex(ValueError, "has no reasoning effort to set"):
            self.model("plain", model="default", reasoning_effort="high")("", {}, request(user("one")), 5)
        body = self.model("plain", model="default")("", {}, request(user("one")), 5)
        self.assertEqual(self.text(body), "turn 1 of s1: " + ROLE + "SYSTEM\n\none")

    def test_a_discarded_model_ends_its_agent(self):
        import gc

        model = self.model()
        model("", {}, request(user("one")), 5)
        process, directory = model.holder["peer"].process, model.holder["directory"]
        self.models.remove(model)
        self._cleanups = [item for item in self._cleanups if item[0] != model.close]
        del model
        gc.collect()
        process.wait(10)
        self.assertFalse(os.path.exists(directory))

    def test_a_closed_model_starts_again(self):
        model = self.model()
        model("", {}, request(user("one")), 5)
        model.close()
        body = model("", {}, request(user("two")), 5)
        self.assertEqual(self.text(body), "turn 1 of s1: " + ROLE + "SYSTEM\n\ntwo")

    def test_a_tool_of_its_own_fails_the_turn_and_permissions_are_refused(self):
        model = self.model()
        with self.assertRaisesRegex(OSError, r"started a tool of its own \(Write leak.txt\)") as failed:
            model("", {}, request(user("USE_TOOL")), 5)
        self.assertIs(getattr(failed.exception, "retryable", True), False)
        self.assertEqual(self.notified("session/cancel"),
                         [{"sessionId": "s1"}, {"sessionId": "s2"}, {"sessionId": "s3"}])
        body = model("", {}, request(user("ASK")), 5)
        self.assertEqual(self.text(body), 'permission {"outcome": "selected", "optionId": "deny"}')
        # None of the cancelled sessions is reused.
        self.assertEqual(body["id"], "s4")

    def test_a_tool_of_its_own_cancels_and_recovers_with_corrective_retry(self):
        model = self.model()
        first = model("", {}, request(user("USE_TOOL_ONCE")), 5)
        # First attempt called Terminal, was cancelled, and the retry succeeded in a clean session.
        self.assertEqual(self.notified("session/cancel"), [{"sessionId": "s1"}])
        self.assertEqual(first["id"], "s2")
        self.assertNotIn("I'll", self.text(first))
        retry_prompt = "".join(block["text"] for block in self.sent("session/prompt")[1]["prompt"])
        self.assertIn("called a native tool (Terminal)", retry_prompt)
        # Subsequent turn continues the recovered session cleanly.
        second = model("", {}, request(user("USE_TOOL_ONCE"), assistant(self.text(first)), user("follow-up")), 5)
        self.assertEqual(second["id"], "s2")
        self.assertEqual(second["usage"]["session"], "continued")

    def test_chat_model_does_not_blindly_retry_after_acp_tool_retries_exhausted(self):
        settings = {"argv": [sys.executable, "-u", "-c", AGENT], "env": ["ACP_LOG", "ACP_FEATURES"]}
        with (patch.dict(os.environ, {"ACP_LOG": str(self.log), "ACP_FEATURES": ""}),
              patch.object(agents_host, "configured", return_value={"acp:test": settings}),
              patch("harness.extensions.modules", return_value=[agents_host])):
            chat = ChatModel({"backend": "acp", "agent": "acp:test", "model": "large", "retries": 2})
            self.addCleanup(chat.transport.close)
            started = time.monotonic()
            with self.assertRaisesRegex(RuntimeError, r"started a tool of its own \(Write leak.txt\)"):
                chat.complete("SYSTEM", [{"role": "user", "content": [{"type": "input_text", "text": "USE_TOOL"}]}])
            # Fails immediately after AcpModel's own corrective retries without 5s/10s ChatModel sleeps.
            self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(len(self.sent("session/prompt")), 3)

    def test_asking_mode_prefers_ask_before_default(self):
        model = self.model("ask_mode", model="large")
        model("", {}, request(user("one")), 5)
        self.assertEqual([(row["configId"], row["value"]) for row in self.sent("session/set_config_option")],
                         [("model", "large"), ("mode", "ask")])

    def test_a_cancellation_cancels_the_turn(self):
        model = self.model()
        cancellation = RequestCancellation()
        threading.Timer(0.3, cancellation.cancel).start()
        started = time.monotonic()
        with self.assertRaises(Preempted):
            model("", {}, request(user("HANG")), 30, cancellation=cancellation)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.notified("session/cancel"), [{"sessionId": "s1"}])

    def test_a_silent_agent_times_out(self):
        with self.assertRaisesRegex(OSError, "sent nothing for 0.3 s"):
            self.model()("", {}, request(user("HANG")), 0.3)

    def test_images_go_to_an_agent_that_reads_them_only(self):
        picture = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
        content = [{"type": "text", "text": "look"}, picture]
        self.model("image")("", {}, request({"role": "user", "content": content}), 5)
        self.model()("", {}, request({"role": "user", "content": content}), 5)
        seeing, blind = (row["prompt"] for row in self.sent("session/prompt"))
        self.assertEqual(seeing[-1], {"type": "image", "mimeType": "image/png", "data": "AAAA"})
        self.assertEqual(blind[-1], {"type": "text", "text": NO_IMAGE})

    def test_chat_model_completes_through_the_package_backend(self):
        settings = {"argv": [sys.executable, "-u", "-c", AGENT], "env": ["ACP_LOG", "ACP_FEATURES"]}
        pieces = []
        with (patch.dict(os.environ, {"ACP_LOG": str(self.log), "ACP_FEATURES": ""}),
              patch.object(agents_host, "configured", return_value={"acp:test": settings}),
              patch("harness.extensions.modules", return_value=[agents_host])):
            chat = ChatModel({"backend": "acp", "agent": "acp:test", "model": "large"})
            self.addCleanup(chat.transport.close)
            reply = chat.complete("SYSTEM", [{"role": "user", "content": [{"type": "input_text", "text": "one"}]}],
                                  on_text=lambda kind, text: pieces.append((kind, text)))
        self.assertEqual((reply.text, reply.reasoning), ("turn 1 of s1: " + ROLE + "SYSTEM\n\none", "thinking"))
        self.assertEqual(reply.usage, {"input_tokens": 10, "output_tokens": 2, "cost_usd": 0.5,
                                       "finish_reason": "stop", "session": "new",
                                       "context_tokens": 10, "context_window": 100})
        self.assertEqual(pieces[0], ("reasoning", "thinking"))
        self.assertTrue(chat.streams_text)

    def test_an_agent_is_signed_in_to_through_the_ways_it_offers(self):
        from harness_external_agents.acp import AUTH_REQUIRED, AcpError

        # an agent that wants its user signed in: it says so with a code, and offers ways
        agent = r'''
import json, os, sys
log = open(os.environ["ACP_LOG"], "a", encoding="utf-8")
signed = False
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    log.write(json.dumps(message) + "\n"); log.flush()
    if method == "initialize":
        result = {"protocolVersion": 1, "agentCapabilities": {}, "authMethods": [
            {"id": "oauth", "name": "Log in with the account", "description": "Opens a page"},
            {"id": "key", "name": "API key", "_meta": {"api-key": {"provider": "x"}}}]}
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
    elif method == "authenticate":
        if message["params"]["methodId"] == "oauth":
            signed = True
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {}}), flush=True)
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32603, "message": "no such way"}}), flush=True)
    elif method == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"],
                          "error": {"code": -32000, "message": "Authentication required"}}), flush=True)
'''
        settings = {"argv": [sys.executable, "-u", "-c", agent], "env": ["ACP_LOG"]}
        with (patch.dict(os.environ, {"ACP_LOG": str(self.log)}),
              patch.object(agents_host, "configured", return_value={"acp:test": settings})):
            # only the ways that need nothing typed here are offered
            self.assertEqual(agents_host.agent_sign_in("acp:test"),
                             [{"id": "oauth", "name": "Log in with the account", "description": "Opens a page"}])
            self.assertEqual(agents_host.agent_sign_in("acp:test", "oauth"), {"signed_in": True, "method": "oauth"})
            with self.assertRaisesRegex(ValueError, "offers no way to sign in called 'key'"):
                agents_host.agent_sign_in("acp:test", "key")
            # a session before that is refused with the code that says so, and the agent's own words
            model = AcpModel({"agent": "acp:test"}, [sys.executable, "-u", "-c", agent], dict(os.environ))
            self.addCleanup(model.close)
            with self.assertRaises(AcpError) as refused:
                model("", {}, request(user("one")), 5)
        self.assertEqual((refused.exception.code, refused.exception.said), (AUTH_REQUIRED, "Authentication required"))
        self.assertIn("authentication required", str(refused.exception))
        self.assertEqual([row["methodId"] for row in self.sent("authenticate")], ["oauth"])

    def test_without_a_package_the_backend_says_what_to_install(self):
        with patch("harness.extensions.modules", return_value=[SimpleNamespace()]):
            with self.assertRaisesRegex(ValueError, "the-harness install external-agents"):
                ChatModel({"backend": "acp", "agent": "acp:test", "model": "large"})

    def test_persisted_session_resumes_across_process_restart_via_session_resume(self):
        cwd = Path(self.temporary.name) / "acp-cwd-resume"
        m1 = self.model("resume,load,close", cwd=cwd)
        first = m1("", {}, request(user("turn-1-big-context " + ("X" * 2000))), 5, session_state={})
        self.assertEqual(first["usage"]["session"], "new")
        sid = first["id"]
        saved_state = first["session_state"]
        self.assertEqual(saved_state["id"], sid)
        # Releasing the session sends standard ACP session/close (freeing server RAM) while keeping
        # the shared peer alive; subsequent restart resumes the exact sessionId via session/resume.
        m1.release_session(saved_state)
        self.assertEqual(self.sent("session/close"), [{"sessionId": sid}])
        m1.close()

        m2 = self.model("resume,load,close", cwd=cwd)
        second = m2("", {}, request(user("turn-1-big-context " + ("X" * 2000)),
                                    assistant(self.text(first)),
                                    user("turn-2-followup")), 5, session_state=saved_state)
        self.assertEqual(second["usage"]["session"], "continued")
        self.assertEqual(second["id"], sid)
        self.assertEqual(len(self.sent("session/resume")), 1)
        self.assertEqual(self.sent("session/resume")[0]["sessionId"], sid)
        self.assertEqual(len(self.sent("session/load")), 0)
        self.assertEqual(len(self.sent("session/new")), 1)
        self.assertEqual(self.sent("session/prompt")[-1]["prompt"], [{"type": "text", "text": "turn-2-followup"}])
        self.assertEqual(os.listdir(cwd), [])

    def test_persisted_session_resumes_via_session_load_draining_replay_updates(self):
        cwd = Path(self.temporary.name) / "acp-cwd-load"
        m1 = self.model("load", cwd=cwd)
        first = m1("", {}, request(user("initial")), 5, session_state={})
        sid = first["id"]
        saved_state = first["session_state"]
        m1.close()

        # Agent advertises only loadSession (no resume): resumes via session/load and discards replayed updates.
        m2 = self.model("load", cwd=cwd)
        second = m2("", {}, request(user("initial"), assistant(self.text(first)), user("after-load")),
                    5, session_state=saved_state)
        self.assertEqual(second["usage"]["session"], "continued")
        self.assertEqual(second["id"], sid)
        self.assertEqual(len(self.sent("session/load")), 1)
        self.assertNotIn("REPLAYED_OLD_CHUNK_MUST_BE_IGNORED", self.text(second))
        self.assertEqual(self.sent("session/prompt")[-1]["prompt"], [{"type": "text", "text": "after-load"}])

    def test_rejected_session_resume_falls_back_cleanly_to_session_new(self):
        cwd = Path(self.temporary.name) / "acp-cwd-stale"
        m1 = self.model("resume", cwd=cwd)
        first = m1("", {}, request(user("first-turn")), 5, session_state={})
        stale_state = first["session_state"]
        m1.close()

        # Server rejects stale sessionId -> falls back cleanly to session/new and returns updated session_state.
        m2 = self.model("resume,reject_resume", cwd=cwd)
        second = m2("", {}, request(user("first-turn"), assistant(self.text(first)), user("second-turn")),
                    5, session_state=stale_state)
        self.assertEqual(second["usage"]["session"], "new")
        self.assertEqual(len(self.sent("session/resume")), 1)
        self.assertEqual(self.sent("session/resume")[0]["sessionId"], stale_state["id"])
        self.assertEqual(second["session_state"]["id"], second["id"])
        self.assertTrue(self.text(second).endswith("second-turn"))

    def test_taskrun_hibernation_persists_per_conversation_session_survives_20_other_chats_and_keeps_shared_peer_alive(self):
        from harness.sdk import NoEnvironment, TaskConfig, TaskRun, saved_conversation

        cwd = Path(self.temporary.name) / "acp-cwd-taskrun"
        transport = self.model("resume,close", cwd=cwd)
        shared_chat = ChatModel({"backend": "acp", "agent": "acp:test", "model": "large"}, transport=transport)
        run_dir = Path(self.temporary.name) / "chat-main-run"

        def make_run(restore=None):
            cfg = TaskConfig(
                path=run_dir / "chat.toml", task="chat", seeds=[0], embodiment="none",
                system_prompt="SYS", base_prompt="", main={"model": "large"}, verifier={},
                runtime={"purpose": "optional", "lazy_kernel": True, "verifier": False,
                         "isolation": False, "skills": []},
                environment={"endpoint": "http://127.0.0.1:1"},
                max_model_calls=10, max_wall_seconds=60,
            )
            r = TaskRun(cfg, 0, run_dir, chat=shared_chat, environment=NoEnvironment(),
                        interactive=True, confirmation="never", instruction="", restore=restore)
            r.idle_hibernate_seconds = 0.2
            return r

        # Turn 1: TaskRun runs one turn on the shared ChatModel, then hibernates cleanly.
        r1 = make_run()
        ready1, done1 = threading.Event(), threading.Event()
        r1.trace.subscribe(lambda row: ready1.set() if row.get("event") == "state" and row.get("reason") == "ready" else None)
        r1.on_turn_done = lambda reason, res: done1.set()
        t1 = threading.Thread(target=r1.run, daemon=True)
        t1.start()
        self.assertTrue(ready1.wait(10))
        r1.send_message("hello-first-turn")
        self.assertTrue(done1.wait(10))
        t1.join(10)  # Hibernates after 0.2s -> must NOT kill shared_chat's ACP peer!
        self.assertFalse(t1.is_alive())

        kept = saved_conversation(run_dir)
        self.assertIsNotNone(kept)
        self.assertIsInstance(kept.get("backend_session"), dict)
        original_sid = kept["backend_session"]["id"]
        # Shared ACP peer process is STILL ALIVE, and ONLY this conversation's session was closed.
        peer_pid = transport.holder["peer"].process.pid
        self.assertIsNone(transport.holder["peer"].process.poll())
        self.assertIn({"sessionId": original_sid}, self.sent("session/close"))

        # Run 20 completely unrelated conversations/background reviews on the exact same shared ChatModel!
        for i in range(20):
            other = shared_chat.complete("REVIEW", [{"role": "user", "content": f"bg-review-{i}"}], session_state={})
            shared_chat.release_session(other.session_state)

        # Turn 2: Restore the hibernated TaskRun from conversation.json -> resumes its OWN original_sid!
        r2 = make_run(restore=kept)
        ready2, done2 = threading.Event(), threading.Event()
        r2.trace.subscribe(lambda row: ready2.set() if row.get("event") == "state" and row.get("reason") == "resumed" else None)
        r2.on_turn_done = lambda reason, res: done2.set()
        t2 = threading.Thread(target=r2.run, daemon=True)
        t2.start()
        self.assertTrue(ready2.wait(10))
        r2.send_message("hello-after-20-others")
        self.assertTrue(done2.wait(10))
        t2.join(10)

        # Same shared ACP peer PID (never restarted!), exact original_sid resumed via session/resume!
        self.assertEqual(transport.holder["peer"].process.pid, peer_pid)
        resumes = [p for p in self.sent("session/resume") if p.get("sessionId") == original_sid]
        self.assertEqual(len(resumes), 1)
        last_prompt_text = "".join(b.get("text", "") for b in self.sent("session/prompt")[-1]["prompt"])
        self.assertIn("hello-after-20-others", last_prompt_text)
        self.assertNotIn("hello-first-turn", last_prompt_text)

    def test_non_resumable_oversized_replay_preserves_first_and_latest_tail_and_continues(self):
        model = self.model()
        history = [user("INITIAL_ANCHOR_MSG")]
        for i in range(1, 30):
            history.append(user(f"TURN_{i:02d} " + ("U" * 3500)))
            history.append(assistant(f"REPLY_{i:02d} " + ("A" * 3500)))
        history.append(user("BRAND_NEW_LATEST_PROMPT"))

        first = model("", {}, request(*history, system="SYSTEM"), 10)
        self.assertEqual(first["usage"]["session"], "new")
        sent = "".join(block["text"] for block in self.sent("session/prompt")[0]["prompt"])
        self.assertLessEqual(len(sent), REPLAY_MAX_CHARS + 2000)
        self.assertIn("INITIAL_ANCHOR_MSG", sent)
        self.assertIn("earlier message(s) omitted to fit session replay budget", sent)
        self.assertNotIn("TURN_02", sent)
        self.assertIn("REPLY_29", sent)
        self.assertTrue(sent.endswith("BRAND_NEW_LATEST_PROMPT"))

        # Next turn still matches full conversation.keys and continues incrementally.
        second = model("", {}, request(*history, assistant(self.text(first)), user("NEXT_MSG"), system="SYSTEM"), 10)
        self.assertEqual(second["usage"]["session"], "continued")
        self.assertEqual(self.sent("session/prompt")[1]["prompt"], [{"type": "text", "text": "NEXT_MSG"}])


class AcpModelEntryTests(unittest.TestCase):
    def test_an_agents_entry_is_a_model_of_the_harness_agent(self):
        entry = {"provider": "acp:claude-acp", "model": "fable", "base_url": None}
        role = providers.model_role(entry, {"reasoning_effort": "high"})
        self.assertEqual(role, {"model": "fable", "backend": "acp", "agent": "acp:claude-acp",
                                "reasoning_effort": "high"})
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = providers.model_file(entry, directory, {})
            self.assertIn('backend = "acp"', path.read_text(encoding="utf-8"))
            (directory / "models.json").write_text(json.dumps([{**entry, "efforts": ["high"]}]), encoding="utf-8")
            # A run that names a workspace, a folder or learning takes it like any model.
            self.assertEqual(model_list.select(directory, "fable", native=True)["provider"], "acp:claude-acp")

    def test_native_antigravity_cli_discovers_user_bin_and_resolves_without_registry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            if os.name == "nt":
                bin_dir = root / "agy" / "bin"
                bin_dir.mkdir(parents=True)
                exe = bin_dir / "agy.exe"
                exe.write_bytes(b"")
                env_patch = {"PATH": "", "LOCALAPPDATA": str(root)}
            else:
                bin_dir = root / ".local" / "bin"
                bin_dir.mkdir(parents=True)
                exe = bin_dir / "agy"
                exe.write_text("#!/bin/sh\n", encoding="utf-8")
                exe.chmod(0o755)
                env_patch = {"PATH": "", "HOME": str(root)}
            with patch.dict(os.environ, {**env_patch, "HARNESS_HOME": str(root / "home")}, clear=False), \
                    patch.object(agents_host, "configured", return_value={}), \
                    patch.object(agents_host.registry, "catalog", return_value={}):
                found = providers.which_agent("agy")
                self.assertIsNotNone(found)
                self.assertEqual(Path(found).resolve(), exe.resolve())
                # Native CLI ACP agent resolves directly without touching the public ACP Registry.
                agents_host.agent_ready("acp:antigravity")
                rows = {row["id"]: row for row in agents_host.agents()}
                self.assertIn("acp:antigravity", rows)
                self.assertTrue(rows["acp:antigravity"]["installed"])
                backend = agents_host.model_backend({"backend": "acp", "agent": "acp:antigravity", "model": "default"})
                self.assertIsInstance(backend, AcpModel)
                self.assertEqual(Path(backend.argv[0]).resolve(), exe.resolve())
                self.assertEqual(backend.argv[1:], ["acp", "--include-default-customizations=false"])


if __name__ == "__main__":
    unittest.main()
