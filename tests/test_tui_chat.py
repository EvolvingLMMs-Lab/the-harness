"""The terminal chat driven by its keys, as a person presses them: the chat itself over a
pipe, an identity's conversation on a host that answers from memory (its messages, what it does
now, what waits, stop).

Input: Enter sends and the four newline keys do not, a paste never sends, Up and Down move in
a draft before they walk the history, a cleared draft comes back, Ctrl+D deletes forward or
leaves, Ctrl+R searches, ? opens the keys only on an empty input, / lists and completes
commands and answers an unknown one as Claude Code does, a skill is a command.
While it works: what it does shows, and what waits is listed, Esc stops it, an approval is
answered with the arrows, a number, Enter, Esc or a note, Shift+Tab changes the approval level,
Alt+P opens the models and keeps the draft. The user's keybindings file applies without a
restart and its mistakes are said."""
import asyncio
import io
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import helpers  # noqa: F401
from prompt_toolkit.application import create_app_session
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.text import Text

from harness.host.client import RemoteError
from harness.tui import agent as life_view
from harness.tui import keys, views
from harness.tui.chat import Chat, console
from harness.words import word

ENTER, ESC, UP, DOWN, TAB = "\r", "\x1b", "\x1b[A", "\x1b[B", "\t"
CTRL_C, CTRL_D, CTRL_J, CTRL_R, CTRL_S, CTRL_UNDERSCORE = "\x03", "\x04", "\n", "\x12", "\x13", "\x1f"


class Host:
    """A session host's /api/agent routes for one identity, in memory: the messages of its main
    conversation, what it did and does now, and what waits while it is stopped. (`state` of a host is of the host itself.)"""

    url = "http://127.0.0.1:0"

    def __init__(self):
        self.records, self.waiting, self.live, self.busy = [], [], None, False
        self.calls, self.life, self.works, self.quota, self.titles = [], "running", [], None, {}
        self.stopping, self.takes_a_while = False, False  # what goes on is to stop; it does not stop at once
        self.answers_stop, self.refuses_stop = threading.Event(), False  # the answer to a stop comes once this is set, long after it took effect
        self.answers_stop.set()

    def record(self, event, **data):
        self.records.append({"seq": len(self.records) + 1, "event": event, "time": time.time(), **data})

    def finish(self, text="done"):
        self.record("reply", text=text)
        self.busy, self.live = False, None

    def resume(self):
        """It goes on: what waited enters."""
        self.life, waiting, self.waiting = "running", self.waiting, []
        for row in waiting:
            self.record("user", text=row["text"], from_owner=True)
        self.busy = bool(waiting)

    def get(self, path):
        parts = urlsplit(path)
        name, query = parts.path.rsplit("/", 1)[1], {key: value[0] for key, value in parse_qs(parts.query).items()}
        self.calls.append(("GET", name, query))
        if name == "life":
            return {"busy": ["main"] if self.busy else [], "state": self.life, "problem": None, "spent_today": 0.12, "quota": self.quota}
        if name == "chats":
            return {"chats": [{"chat": "main", "title": "Main conversation", "updated": 1.0}]}
        if name == "chat":
            return {"records": [row for row in self.records if row["seq"] > int(query.get("after") or 0)], "live": self.live,
                    "busy": self.busy, "stopping": self.stopping, "state": self.life, "problem": None, "waiting": list(self.waiting)}
        if name == "steps":
            return {"works": self.works, "before": None}
        raise RemoteError("no such route")

    def post(self, path, body, timeout=None):
        name = urlsplit(path).path.rsplit("/", 1)[1]
        self.calls.append(("POST", name, body))
        if name == "say":
            text = "\n".join(block["text"] for block in body["content"] if block["type"] == "text")
            if self.life != "running":
                self.waiting.append({"id": f"w{len(self.waiting)}", "text": text, "queued": time.time(), "files": []})
                return {"chat": "main", "queued": self.waiting[-1]["id"]}
            self.record("user", text=text, from_owner=True)
            self.busy = True
            return {"chat": "main", "message_id": "m"}
        if name == "attach":
            return {"id": "att1", "uri": "attachment:att1", "name": body.get("name"), "mime": body.get("type")}
        if name == "opened":
            return {"ok": True}
        if name == "stop" and self.refuses_stop:
            raise RemoteError("the stop did not come through")
        if name == "stop" and self.takes_a_while:
            self.stopping = self.busy
            answer = {"chat": "main", "stopped": self.busy, "stopping": self.busy}
            self.answers_stop.wait(10)
            return answer
        if name == "stop":
            stopped, self.busy, self.live = self.busy, False, None
            self.works = [{"work": 1, "time": time.time(), "ended": time.time(), "state": "stopped", "steps": []}] if stopped else []
            return {"chat": "main", "stopped": stopped, "stopping": False}
        raise RemoteError("no such route")

    def posted(self, name):
        return [body for method, route, body in self.calls if method == "POST" and route == name]


class ColourTests(unittest.TestCase):
    def test_what_asks_for_a_look_is_read_on_a_light_and_on_a_dark_terminal(self):
        def light(colour):
            return sum(part * ((value / 12.92) if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
                       for part, value in zip((0.2126, 0.7152, 0.0722), (one / 255 for one in colour)))

        out = io.StringIO()
        console("truecolor", file=out, width=80).print(Text("careful", style="yellow"))
        said = light([int(one) for one in re.search(r"38;2;(\d+);(\d+);(\d+)m", out.getvalue()).groups()])
        self.assertGreaterEqual(1.05 / (said + 0.05), 4.5)
        self.assertGreaterEqual((said + 0.05) / (light((12, 12, 12)) + 0.05), 3)


class Driven(unittest.IsolatedAsyncioTestCase):
    """The chat over a pipe, in folders of its own."""

    identity = {"id": "default", "name": "default"}

    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.data = Path(self.folder.name)
        environ = mock.patch.dict(os.environ, {"HARNESS_HOME": self.folder.name, "HARNESS_DATA": self.folder.name})
        environ.start()
        self.addCleanup(environ.stop)
        before = os.getcwd()
        os.chdir(self.folder.name)
        self.addCleanup(os.chdir, before)
        for name, seconds in (("POLL", 0.02), ("FAST", 0.02), ("LOOK", 0.05)):
            patched = mock.patch.object(life_view, name, seconds)
            patched.start()
            self.addCleanup(patched.stop)
        bound = set(keys.bound)
        self.addCleanup(lambda: (keys.bound.clear(), keys.bound.update(bound)))
        self.pipe = self.enterContext(create_pipe_input())
        self.enterContext(create_app_session(input=self.pipe, output=DummyOutput()))
        self.host = None

    async def open(self, host=None, identity=True):
        self.host = host
        start = SimpleNamespace(identity=self.identity if identity else None, named=False)
        self.chat = Chat(host=host, start=start if identity else None, input=self.pipe, output=DummyOutput())
        self.printed = []
        self.chat._print = lambda *lines: self.printed.extend(str(getattr(line, "plain", getattr(line, "markup", line)))
                                                             for line in lines)
        if host is None:
            self.sent = []
            self.chat.send = lambda text, files=(), **more: self.sent.append((text, list(files)))
            self.chat._open = lambda: None
        # What the app throws where nobody waits for it would stop it with "Press ENTER to continue", and the keys that follow are lost.
        self.thrown = []
        asyncio.get_running_loop().set_exception_handler(lambda _loop, what: self.thrown.append(what.get("exception") or what["message"]))
        self.running = asyncio.ensure_future(self.chat.app.run_async(pre_run=self.chat._begin, set_exception_handler=False))
        await self.until(lambda: self.chat.app.is_running and self.chat.app.render_counter > 0)
        if host is not None:
            await self.until(lambda: self.chat.conversation is not None and self.chat.status != "starting")
        return self.chat

    async def asyncTearDown(self):
        chat = getattr(self, "chat", None)
        if chat is not None:
            chat.stop.set()
            if not self.running.done():
                chat.app.exit()
            await asyncio.wait_for(self.running, 3)
            self.assertEqual(self.thrown, [])

    async def press(self, *texts):
        for text in texts:
            self.pipe.send_text(text)
            await asyncio.sleep(0.06)

    async def until(self, condition, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition():
                return
            await asyncio.sleep(0.02)
        self.fail("it did not happen in time")

    def text(self, fragments) -> str:
        return "".join(part[1] for part in fragments)


class InputTests(Driven):
    async def test_enter_sends_and_the_newline_keys_start_a_line(self):
        chat = await self.open()
        await self.press("one", keys.carrier("shift+enter"), "two", CTRL_J, "three", ESC + ENTER, "four\\", ENTER, "five")
        self.assertEqual(chat.buffer.text, "one\ntwo\nthree\nfour\nfive")
        self.assertEqual(self.sent, [])
        await self.press(ENTER)
        self.assertEqual(self.sent, [("one\ntwo\nthree\nfour\nfive", [])])
        self.assertEqual(chat.buffer.text, "")

    async def test_a_paste_of_lines_never_sends_and_a_long_one_is_a_chip(self):
        chat = await self.open()
        await self.press("\x1b[200~first\rsecond\r\x1b[201~")
        self.assertEqual((chat.buffer.text, self.sent), ("first\nsecond\n", []))
        await self.press(CTRL_C)
        long = "\n".join(f"row {number}" for number in range(40))
        await self.press("see ", "\x1b[200~" + long + "\x1b[201~")
        self.assertEqual(chat.buffer.text, "see [Pasted text #1 +39 lines]")
        await self.press(ENTER)
        self.assertEqual(self.sent, [("see " + long, [])])
        await self.press(UP)  # recalled as it was typed, and sent whole again
        self.assertEqual(chat.buffer.text, "see [Pasted text #1 +39 lines]")

    async def test_up_and_down_move_in_the_draft_before_they_walk_the_history(self):
        chat = await self.open()
        await self.press("first message", ENTER, "second message", ENTER, "second message", ENTER)
        await self.press("top", CTRL_J, "bottom")
        await self.press(UP)
        self.assertEqual((chat.buffer.text, chat.buffer.document.cursor_position_row), ("top\nbottom", 0))
        await self.press(UP)   # from the first row: the history, the same message sent twice once
        self.assertEqual(chat.buffer.text, "second message")
        await self.press(UP)
        self.assertEqual(chat.buffer.text, "first message")
        await self.press(DOWN, DOWN)
        self.assertEqual(chat.buffer.text, "top\nbottom")  # past the newest: the draft again
        history = [json.loads(line) for line in (self.data / "history.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(row["text"], row["cwd"]) for row in history],
                         [("first message", os.getcwd()), ("second message", os.getcwd())])

    async def test_ctrl_c_clears_the_draft_up_brings_it_back_and_twice_leaves(self):
        chat = await self.open()
        await self.press("a draft worth keeping", CTRL_C)
        self.assertEqual(chat.buffer.text, "")
        self.assertIn("Press Ctrl-C again to exit", self.text(chat._hint()))
        await asyncio.sleep(0.9)  # past the time a second press would leave
        await self.press(UP)
        self.assertEqual(chat.buffer.text, "a draft worth keeping")
        await self.press(CTRL_C, CTRL_C)
        await asyncio.wait_for(self.running, 2)

    async def test_ctrl_d_deletes_forward_with_text_and_leaves_twice_without(self):
        chat = await self.open()
        await self.press("abc", "\x01", CTRL_D)   # Ctrl+A, then Ctrl+D
        self.assertEqual(chat.buffer.text, "bc")
        self.assertFalse(self.running.done())
        await self.press(CTRL_C, CTRL_D)
        self.assertIn("Press Ctrl-D again to exit", self.text(chat._hint()))
        self.assertFalse(self.running.done())
        await self.press(CTRL_D)
        await asyncio.wait_for(self.running, 2)

    async def test_ctrl_r_searches_and_tab_enter_and_ctrl_c_end_it(self):
        chat = await self.open()
        await self.press("deploy to staging", ENTER, "deploy to production", ENTER, "half typed")
        await self.press(CTRL_R, "deploy")
        self.assertEqual(self.text(chat._searching()), "search prompts: deploy")
        self.assertEqual(chat.buffer.text, "deploy to production")
        await self.press(CTRL_R)   # again: the match before it
        self.assertEqual(chat.buffer.text, "deploy to staging")
        await self.press(TAB)      # taken, and edited on
        self.assertIsNone(chat.search)
        await self.press(" now")
        self.assertEqual(chat.buffer.text, "deploy to staging now")
        await self.press(CTRL_C, CTRL_R, "zzz")
        self.assertEqual(self.text(chat._searching()), "no matching prompt: zzz")
        await self.press(CTRL_C)   # back to what was typed
        self.assertEqual((chat.search, chat.buffer.text), (None, ""))
        await self.press(CTRL_R, "production", ENTER)   # taken and sent
        self.assertEqual(self.sent[-1], ("deploy to production", []))

    async def test_the_question_mark_opens_the_keys_only_on_an_empty_input(self):
        chat = await self.open()
        await self.press("?")
        self.assertTrue(chat.help)
        self.assertEqual(chat.buffer.text, "")
        panel = self.text(chat._keys())
        for expected in ("! for shell mode", "/ for commands", "@ for file paths", "ctrl+o to see the transcript", "ctrl+_ to undo",
                         "alt+p to switch model", "shift+tab to cycle approval level", "ctrl+s to stash prompt", "ctrl+g to edit in $EDITOR",
                         "/keybindings to customize"):
            self.assertIn(expected, panel)
        await self.press(ESC)
        await self.until(lambda: not chat.help)
        self.assertFalse(chat.help)
        await self.press("why", "?")
        self.assertEqual((chat.buffer.text, chat.help), ("why?", False))

    async def test_stash_and_undo(self):
        chat = await self.open()
        await self.press("alpha beta", CTRL_UNDERSCORE)
        self.assertEqual(chat.buffer.text, "alpha ")     # what was typed goes a word at a time
        await self.press("gamma", CTRL_S)
        self.assertEqual(chat.buffer.text, "")
        await self.press("something first", ENTER)       # the stash comes back once that is sent
        self.assertEqual(chat.buffer.text, "alpha gamma")

    async def test_the_readline_keys(self):
        chat = await self.open()
        await self.press("run src/utils/foo.ts", ESC + "b", ESC + "b", "X")   # Alt+B twice
        self.assertEqual(chat.buffer.text, "run src/utils/Xfoo.ts")
        await self.press("\x17")                                              # Ctrl+W: back to the whitespace
        self.assertEqual(chat.buffer.text, "run foo.ts")
        await self.press("\x19")                                              # Ctrl+Y pastes it back
        self.assertEqual(chat.buffer.text, "run src/utils/Xfoo.ts")
        await self.press("\x0b", "\x15")                                      # Ctrl+K, Ctrl+U
        self.assertEqual(chat.buffer.text, "")
        await self.press("one two", ESC + "\x7f")                             # Alt+Backspace
        self.assertEqual(chat.buffer.text, "one ")

    async def test_option_arrows_move_to_word_boundaries_without_changing_the_draft(self):
        chat = await self.open()
        draft = "run src/utils/foo.ts"
        for left, right in ((ESC + "[1;3D", ESC + "[1;3C"),
                            (ESC + ESC + "[D", ESC + ESC + "[C")):
            with self.subTest(left=repr(left)):
                chat.buffer.set_document(Document(draft, len(draft)))
                for arrow, position in ((left, 18), (left, 14), (right, 17), (right, 20),
                                        (right, 20), (ESC + "[D", 19)):
                    await self.press(arrow)
                    self.assertEqual((chat.buffer.cursor_position, chat.buffer.text), (position, draft))
        self.assertEqual(self.sent, [])

    async def test_the_command_list_filters_completes_and_answers_an_unknown_command(self):
        chat = await self.open()
        await self.press("/mod")
        await self.until(lambda: chat.buffer.complete_state is not None)
        self.assertEqual([found.text for found in chat.buffer.complete_state.completions], ["/model"])   # /mode is a session's
        await self.press(TAB)
        self.assertEqual(chat.buffer.text, "/model")
        await self.press(CTRL_C, "/nope", ENTER)
        await self.until(lambda: any("Unknown command: /nope" in line for line in self.printed))
        await self.press("/modle", ENTER)
        await self.until(lambda: any("Unknown command: /modle. Did you mean /model?" in line for line in self.printed))
        self.assertEqual(self.sent, [])

    async def test_aliases_run_the_command_they_stand_for(self):
        chat = await self.open()
        with mock.patch.object(Chat, "do_config") as config, mock.patch.object(Chat, "do_usage") as usage:
            await self.press("/settings", ENTER, "/cost week", ENTER)
            await self.until(lambda: config.called and usage.called)
        config.assert_called_once_with("")
        usage.assert_called_once_with("week")
        await self.press("/quit", ENTER)
        await asyncio.wait_for(self.running, 2)
        self.assertIsNotNone(chat)


class WorkingTests(Driven):
    async def test_what_is_said_is_shown_once_also_while_it_works(self):
        host = Host()
        chat = await self.open(host)
        await self.press("first task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        await self.press("and this", ENTER)
        await self.until(lambda: len([row for row in chat.seen if row["event"] == "user"]) == 2)
        self.assertEqual([self.printed.count(line) for line in ("› first task", "› and this")], [1, 1])

    async def test_what_is_said_while_it_is_paused_waits_and_is_listed(self):
        host = Host()
        host.life = "paused"
        chat = await self.open(host)
        await self.press("first", ENTER)
        await self.until(lambda: len(chat.unsent) == 1)
        self.assertEqual(self.text(chat._waits()), f"› [{word('message', 'waiting')}] first")
        chat.lang = "zh"
        self.assertEqual(self.text(chat._waits()), "› [等待中] first")
        chat.lang = "en"
        self.assertIn(word("life", "paused"), self.text(chat._status()))
        await self.press("second", ENTER)
        await self.until(lambda: len(chat.unsent) == 2)
        await self.press(UP)                                # the history, not what waits
        self.assertEqual(chat.buffer.text, "second")
        host.resume()
        await self.until(lambda: not chat.unsent and "› second" in self.printed)
        self.assertEqual([self.printed.count(line) for line in ("› first", "› second")], [1, 1])

    async def test_escape_stops_what_runs(self):
        host = Host()
        chat = await self.open(host)
        await self.press("a long task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        await self.press(ESC)
        await self.until(lambda: "  ⎿  Stopped · Worked for 0s" in self.printed and chat.status == "IDLE", 4)
        self.assertEqual(host.posted("stop"), [{"identity": "default", "chat": "main"}])
        self.assertFalse(chat.interrupted)

    async def test_what_begins_after_a_stop_goes_on_and_can_be_stopped(self):
        host = Host()
        host.takes_a_while = True
        chat = await self.open(host)
        await self.press("a long task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        await self.press(ESC)
        await self.until(lambda: host.stopping and "Stopping" in self.text(chat._working()), 4)
        host.stopping = False  # that is over, and a new message led to another
        await self.until(lambda: "esc to interrupt" in self.text(chat._working()), 4)
        await self.press(ESC)
        await self.until(lambda: len(host.posted("stop")) == 2, 4)
        host.busy = host.stopping = False
        await self.until(lambda: (chat.status, chat.interrupted) == ("IDLE", False), 4)

    async def read_again(self, host):
        """The conversation was read twice more: what the first of them said is on the screen."""
        reads = lambda: sum(call[:2] == ("GET", "chat") for call in host.calls)
        before = reads()
        await self.until(lambda: reads() >= before + 3)

    async def test_a_stop_that_returns_late_says_nothing_of_what_goes_on_by_then(self):
        returns, returned, stop = threading.Event(), threading.Event(), life_view.AgentChat.stop
        self.addCleanup(returns.set)

        def late(conversation):
            try:
                return stop(conversation)
            finally:
                returns.wait(10)
                returned.set()

        host = Host()
        host.takes_a_while = True
        with mock.patch.object(life_view.AgentChat, "stop", late):
            chat = await self.open(host)
            await self.press("a long task", ENTER)
            await self.until(lambda: chat.status == "RUNNING")
            await self.press(ESC)
            await self.until(lambda: host.stopping and chat.conversation.stopping)
            host.busy = host.stopping = False
            await self.until(lambda: (chat.status, chat.interrupted) == ("IDLE", False))
            returns.set()
            await self.until(returned.is_set)
            await self.read_again(host)
            self.assertEqual((chat.status, chat.interrupted), ("IDLE", False))

    async def test_what_begins_before_a_stop_is_answered_goes_on_and_can_be_stopped(self):
        host = Host()
        host.takes_a_while = True
        self.addCleanup(host.answers_stop.set)
        chat = await self.open(host)
        await self.press("a long task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        host.answers_stop.clear()
        await self.press(ESC)
        await self.until(lambda: chat.conversation.stopping)
        self.assertIn("Stopping", self.text(chat._working()))
        host.stopping = False  # that is over, and a new message led to another
        await self.until(lambda: "esc to interrupt" in self.text(chat._working()))
        host.answers_stop.set()
        await self.read_again(host)
        self.assertIn("esc to interrupt", self.text(chat._working()))
        await self.press(ESC)
        await self.until(lambda: len(host.posted("stop")) == 2 and host.stopping)
        host.busy = host.stopping = False
        await self.until(lambda: (chat.status, chat.interrupted) == ("IDLE", False))

    async def test_a_stop_whose_effect_was_over_before_it_was_seen_leaves_what_began_since(self):
        host = Host()
        chat = await self.open(host)
        await self.press("a long task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        with mock.patch.object(host, "post", side_effect=lambda path, body, timeout=None: {"chat": "main", "stopped": True, "stopping": True}):
            await self.press(ESC)  # another goes on by the time that the conversation is read
            await self.until(lambda: not chat.interrupted)
        self.assertIn("esc to interrupt", self.text(chat._working()))

    async def test_a_stop_that_fails_can_be_asked_for_again(self):
        host = Host()
        host.refuses_stop = True
        chat = await self.open(host)
        await self.press("a long task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        await self.press(ESC)
        await self.until(lambda: any("did not come through" in line for line in self.printed) and not chat.interrupted)
        self.assertEqual(chat.status, "RUNNING")
        host.refuses_stop = False
        await self.press(ESC)
        await self.until(lambda: (chat.status, chat.interrupted) == ("IDLE", False))

    async def test_what_comes_after_it_was_stopped_before_its_first_step_is_shown(self):
        host = Host()
        chat = await self.open(host)
        await self.press("a long task", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        await self.press(ESC)
        await self.until(lambda: "  ⎿  Stopped · Worked for 0s" in self.printed)
        host.finish("what came later")
        await self.until(lambda: chat.status == "IDLE" and any("what came later" in line for line in self.printed))
        self.assertIs(chat.host, host)

    async def test_what_it_does_shows_with_the_time_it_takes(self):
        host = Host()
        chat = await self.open(host)
        await self.press("write something", ENTER)
        await self.until(lambda: chat.status == "RUNNING")
        self.assertRegex(self.text(chat._working()), r"Working… \(\d+s · esc to interrupt\)")
        host.live = {"job": "wake 7", "text": "", "reasoning": "", "since": time.time() - 75}
        await self.until(lambda: chat.live is not None)
        self.assertRegex(self.text(chat._working()), r"Thinking… \(1m 1\ds · esc to interrupt\)")
        host.live = {**host.live, "step": {"step": "7.0", "path": "/notes.md", "program": "read", "files": [{"path": "C:/w/notes.md", "name": "notes.md"}], "state": "in progress"}}
        await self.until(lambda: bool(chat.live.get("step")))
        self.assertRegex(self.text(chat._working()), r"Read notes\.md \(1m 1\ds · esc to interrupt\)")
        host.live = {**host.live, "text": "A **bold** start"}
        await self.until(lambda: chat.live["text"])
        self.assertIn("A bold start", "".join(part[1] for part in chat._writing().__pt_formatted_text__()))
        host.finish("A **bold** start, and its end.")
        await self.until(lambda: chat.live is None and chat.status == "IDLE" and any("its end" in line for line in self.printed))
        self.assertEqual(sum("its end" in line for line in self.printed), 1)

    async def test_an_approval_is_answered_with_arrows_a_number_escape_or_a_note(self):
        chat = await self.open(identity=False)
        answers = []
        chat.conversation = SimpleNamespace(confirm=lambda accept, reason="", request_id=None, remember=None:
                                            answers.append((request_id, accept, reason, remember)))
        chat.status = "RUNNING"

        async def asked(number, *keys_):
            chat._asked({"what": "git push origin main", "request_id": number,
                         "options": [("once", "Allow once"), ("session", "Allow for this session"), (None, "Deny")]})
            if number == 1:
                shown = self.text(chat._asking())
                for expected in ("git push origin main", "1. Allow once", "2. Allow for this session", "3. Deny", "tab to add a note"):
                    self.assertIn(expected, shown)
                self.assertEqual(chat.buffer.text, "")       # the draft is aside while the question has the keys
            await self.press(*keys_)
            await self.until(lambda: len(answers) == number)

        await self.press("a draft")
        await asked(1, DOWN, UP, ENTER)                      # the arrows, then Enter on "Allow once"
        self.assertEqual(chat.buffer.text, "a draft")
        await asked(2, "3")                                  # the number of "Deny"
        await asked(3, ESC)                                  # Esc declines
        await asked(4, DOWN, DOWN, TAB, "push to a branch instead", ENTER)   # a note with Deny
        await asked(5, "2")
        self.assertEqual(answers, [(1, True, "", "once"), (2, False, "", None), (3, False, "", None),
                                   (4, False, "push to a branch instead", None), (5, True, "", "session")])

    async def test_a_skill_is_a_command_of_a_session(self):
        chat = await self.open(identity=False)
        chat.skills = [("tidy-notes", "puts the notes of a folder in order")]
        await self.press("/tidy")
        await self.until(lambda: chat.buffer.complete_state is not None)
        self.assertEqual([found.text for found in chat.buffer.complete_state.completions], ["/tidy-notes"])
        await self.press(TAB, " the inbox", ENTER)
        self.assertEqual(self.sent, [("Use your skill tidy-notes. the inbox", [])])

    async def test_a_command_that_is_not_here_is_not_taken_for_one_that_begins_so(self):
        chat = await self.open(Host())
        opened, chat.do_model = [], lambda words: opened.append(words)
        await self.press("/mode")
        await self.until(lambda: chat.buffer.complete_state is not None)
        await self.press(ENTER)
        self.assertEqual((opened, self.printed[-1]), ([], "/mode is for a session, and none is open here"))
        await self.press("/mod")
        await self.until(lambda: chat.buffer.complete_state is not None)
        await self.press(ENTER)
        self.assertEqual(opened, [""])

    async def test_the_status_names_what_it_must(self):
        host = Host()
        chat = await self.open(host)
        await self.until(lambda: chat.conversation.life)
        chat.model = "provider/some-model-name-v4"
        self.assertEqual(self.text(chat._status()).strip(),
                         "default · provider/some-model-name-v4 · $0.12 today")   # in 80 columns
        chat.app.output.get_size = lambda: SimpleNamespace(rows=40, columns=64)   # narrower: the model by its short name
        self.assertEqual(self.text(chat._status()).strip(), "default · some-model-name-v4 · $0.12 today")
        host.quota = {"limit": 5.0, "left": 97, "next": None}
        chat.app.output.get_size = lambda: SimpleNamespace(rows=40, columns=110)
        await self.until(lambda: chat.conversation.life.get("quota"))
        self.assertEqual(self.text(chat._status()).strip(), "default · provider/some-model-name-v4 · $0.12 today · 24-hour limit $5")

    async def test_a_conversation_on_a_platform_is_read_only(self):
        host = Host()
        chat = await self.open(host)
        chat._switch(host, "c-1", "Echo · Lin")
        await self.press("hello", ENTER)
        await self.until(lambda: chat.buffer.text == "hello")          # the draft is back
        self.assertTrue(any("read only" in line for line in self.printed))
        self.assertIn("Echo · Lin (read only)", self.text(chat._status()))
        self.assertEqual(host.posted("say"), [])

    async def test_leaving_says_that_it_goes_on_and_how_to_come_back_and_stop_it(self):
        host = Host()
        chat = await self.open(host)
        said = []
        chat.console = SimpleNamespace(print=lambda line: said.append(line.plain))
        chat._farewell()
        self.assertEqual(said[0], "default goes on in the background.")
        self.assertTrue(any("the-harness" in line and "come back" in line for line in said))
        self.assertTrue(any("the-harness host stop" in line for line in said))


class SettingsTests(Driven):
    async def test_shift_tab_goes_through_the_approval_levels_and_keeps_the_choice(self):
        from harness.settings import Settings

        chat = await self.open(identity=False)
        seen = []
        previous = Settings(self.data).get()["approvals"]["programs"]
        for _ in range(4):
            await self.press("\x1b[Z")
            await self.until(lambda prev=previous: Settings(self.data).get()["approvals"]["programs"] != prev)
            previous = Settings(self.data).get()["approvals"]["programs"]
            seen.append(previous)
        self.assertEqual(sorted(seen), ["allow", "ask_each", "ask_once_session", "never"])
        self.assertIn("approvals: ", self.text(chat._mode()))

    async def test_alt_p_opens_the_models_and_keeps_the_draft(self):
        chat = await self.open()
        opened = []

        async def choose(title, rows, **options):
            opened.append(title)

        async def view(coroutine):
            return await coroutine

        chat._view = view
        with mock.patch.object(views, "choose", side_effect=choose):
            await self.press("half a message", ESC + "p")
            await self.until(lambda: opened)
        self.assertEqual(opened, ["Select model"])
        self.assertEqual(chat.buffer.text, "half a message")

    async def test_the_keybindings_file_applies_without_a_restart_and_its_mistakes_are_said(self):
        chat = await self.open()
        (self.data / "keybindings.json").write_text(json.dumps({"bindings": [{"context": "Chat", "bindings": {
            "f5": "chat:newline", "ctrl+j": None, "ctl+k": "chat:undo"}}]}), encoding="utf-8")
        await self.until(lambda: "f5" in chat.keymap.of("chat:newline"), 6)   # read again by itself
        await self.until(lambda: any("keybindings.json" in line and "'ctl'" in line for line in self.printed))
        await self.press("one", "\x1b[15~", "two")                         # F5 is the newline now
        self.assertEqual(chat.buffer.text, "one\ntwo")
        await self.press(CTRL_J)   # unbound: no longer a newline (the byte a terminal sends for it is Enter's)
        self.assertEqual((chat.buffer.text, self.sent), ("", [("one\ntwo", [])]))
        self.assertNotIn("ctrl+j", self.text(chat._keys()))
        (self.data / "keybindings.json").write_text("{ not json", encoding="utf-8")
        await self.until(lambda: any("not valid JSON" in line for line in self.printed), 6)
        self.assertEqual(chat.keymap.key("chat:newline"), "ctrl+j")        # the defaults, and the chat goes on
        self.assertFalse(self.running.done())

    async def test_the_vim_editing_mode_is_a_setting(self):
        from harness.settings import Settings

        chat = await self.open()
        Settings(self.data).update({"terminal": {"editor_mode": "vim"}})
        await self.until(lambda: chat.vim)
        self.assertIn("-- INSERT --", self.text(chat._hint()))
        await self.press("some words", ESC)
        await self.until(lambda: "-- NORMAL --" in self.text(chat._hint()))
        self.assertIn("-- NORMAL --", self.text(chat._hint()))
        await self.press("0", "d", "w")                     # NORMAL mode: to the start, delete a word
        self.assertEqual(chat.buffer.text, "words")
        await self.press("i", "more ", ENTER)               # INSERT again; Enter still sends
        self.assertEqual(self.sent, [("more words", [])])

    async def test_agent_chat_effort_model_fast_and_completions(self):
        from harness.tui.chat import Completions

        class ModelHost(Host):
            def __init__(self):
                super().__init__()
                self.meta = {"model": "entry-a", "effort": "low", "model_options": {"thinking": "on"}}

            def get(self, path, timeout=None):
                parts = urlsplit(path)
                if parts.path == "/api/app/models/catalog":
                    self.calls.append(("GET", "catalog", {}))
                    return {"models": [{"id": "claude-opus-4", "name": "Opus 4", "description": "Flagship"}], "current": "claude-opus-4"}
                if parts.path.endswith("/chat"):
                    res = super().get(path)
                    res["meta"] = dict(self.meta)
                    return res
                return super().get(path)

            def post(self, path, body, timeout=None):
                if path == "/api/agent/chats":
                    self.calls.append(("POST", "chats", body))
                    self.meta["model"] = body.get("model")
                    self.meta["effort"] = body.get("effort")
                    self.meta["model_options"] = body.get("model_options")
                    return {"chats": []}
                if path == "/api/app/models":
                    self.calls.append(("POST", "app_models", body))
                    return {"entry": {"id": "entry-b", "provider": "acp:claude", "model": body["model"],
                                      "name": body.get("name") or body["model"], "base_url": None,
                                      "enabled": True, "efforts": ["minimal", "high", "max"]}}
                return super().post(path, body, timeout=timeout)

        entry_a = {"id": "entry-a", "provider": "openai", "model": "gpt-5", "name": "GPT-5", "base_url": None,
                   "enabled": True, "efforts": ["low", "high", "max"]}
        entry_b = {"id": "entry-b", "provider": "acp:claude", "model": "claude-opus-4", "name": "Opus 4", "base_url": None,
                   "enabled": True, "efforts": ["minimal", "high", "max"]}
        host = ModelHost()
        with mock.patch("harness.model_list.select", side_effect=lambda d, ident=None, **kw: entry_b if ident == "entry-b" else entry_a),                 mock.patch("harness.model_list.models", return_value=[entry_a, entry_b]),                 mock.patch("harness.providers.save") as global_save:
            chat = await self.open(host)
            await self.until(lambda: chat.conversation.model == "entry-a" and chat.model_effort == "low")
            self.assertEqual(chat.model_options, {"thinking": "on"})
            self.assertIn("low", self.text(chat._status()))
            # Completions.words("effort") reflects active model's declared efforts
            self.assertEqual(Completions(chat).words("effort"), ["default", "low", "high", "max"])
            # /effort posts to /api/agent/chats preserving model and model_options
            chat.do_effort("high")
            await self.until(lambda: any(b.get("effort") == "high" for b in host.posted("chats")))
            self.assertEqual(host.posted("chats")[-1], {
                "identity": "default", "action": "model",
                "model": "entry-a", "effort": "high", "model_options": {"thinking": "on"},
            })
            # _use_model posts to /api/agent/chats and never mutates global providers.save()
            chat._use_model(entry_b, [entry_a, entry_b])
            await self.until(lambda: any(b.get("model") == "entry-b" for b in host.posted("chats"))
                             and chat.model_entry == "entry-b")
            global_save.assert_not_called()
            self.assertEqual(Completions(chat).words("effort"), ["default", "minimal", "high", "max"])
            # _more_models passes fast: True on POST /api/app/models {"action": "use", ...}
            async def fake_view(coro):
                return await coro
            chat._view = fake_view
            with mock.patch.object(views, "_load", side_effect=lambda title, fn: fn()),                     mock.patch.object(views, "choose", new=mock.AsyncMock(return_value=0)):
                await chat._more_models("acp:claude")
            use_posts = [b for m, r, b in host.calls if m == "POST" and r == "app_models"]
            self.assertTrue(use_posts and use_posts[-1].get("fast") is True)
            self.assertEqual(use_posts[-1].get("action"), "use")
        # Fallback when select raises ValueError
        with mock.patch("harness.model_list.select", side_effect=ValueError("none")):
            self.assertEqual(Completions(chat).words("effort"), ["default", "low", "medium", "high"])

    async def test_export_requests_all_records_and_rejects_incomplete_history(self):
        from harness.problems import Problem

        class ExportHost(Host):
            def __init__(self, complete):
                super().__init__()
                self.complete = complete
                self.record("user", text="hello")
                self.record("reply", text="world")

            def get(self, path):
                parts = urlsplit(path)
                name, query = parts.path.rsplit("/", 1)[1], {key: value[0] for key, value in parse_qs(parts.query).items()}
                if name == "chat":
                    self.calls.append(("GET", name, query))
                    res = {"records": list(self.records), "live": None}
                    if self.complete:
                        res["complete"] = True
                    return res
                return super().get(path)

        # Complete response passes all=1 and returns formatted transcript
        host_ok = ExportHost(complete=True)
        chat_ok = await self.open(host_ok)
        exported = chat_ok._plain()
        self.assertIn("› hello", exported)
        self.assertIn("world", exported)
        chat_calls = [q for m, r, q in host_ok.calls if m == "GET" and r == "chat" and q.get("all") == "1"]
        self.assertTrue(chat_calls)

        # Incomplete response raises Problem and refuses to write a truncated file
        host_bad = ExportHost(complete=False)
        chat_bad = await self.open(host_bad)
        with self.assertRaises(Problem) as raised:
            chat_bad._plain()
        self.assertEqual(raised.exception.code, "incomplete_history")
        out_file = self.data / "should_not_exist.txt"
        chat_bad.do_export(str(out_file))
        await self.until(lambda: any("complete conversation history" in line for line in self.printed))
        self.assertFalse(out_file.exists())

    async def test_failed_send_restores_draft_chips_ahead_of_new_input(self):
        class FailingHost(Host):
            def __init__(self):
                super().__init__()
                self.fail_say = False

            def post(self, path, body, timeout=None):
                if urlsplit(path).path.rsplit("/", 1)[1] == "say" and self.fail_say:
                    raise RemoteError("host busy")
                return super().post(path, body, timeout=timeout)

        host = FailingHost()
        chat = await self.open(host)
        long_paste = "line1\nline2\nline3\nline4"
        chip = chat.attachments.paste(long_paste)
        (self.data / "shot.png").write_bytes(b"\x89PNG")
        img_chip = chat.attachments.image(str(self.data / "shot.png"))
        shown = f"check {chip} {img_chip}"

        # 1. A send that fails restores the draft and its chips ahead of newly typed text
        host.fail_say = True
        chat.buffer.set_document(Document("typed after"))
        chat.send("expanded text", [], shown=shown)
        chat.attachments.pastes.clear()  # the chips come back with the draft
        chat.attachments.images.clear()
        await self.until(lambda: chat.buffer.text == f"{shown}\ntyped after")
        expanded, imgs = chat.attachments.expand(chat.buffer.text)
        self.assertIn(long_paste, expanded)
        self.assertEqual(imgs, [str(self.data / "shot.png")])
        # 2. Stale generation failure does NOT overwrite switched chat's input
        chat.buffer.set_document(Document("new chat draft"))
        old_gen = chat.generation
        started = asyncio.Event()

        def slow_fail(text, files=()):
            chat.app.loop.call_soon_threadsafe(started.set)
            time.sleep(0.15)
            raise RemoteError("late failure")

        chat.conversation.send = slow_fail
        chat.send("stale text", [], shown="stale draft")
        await asyncio.wait_for(started.wait(), 3)
        chat.generation = old_gen + 1
        await asyncio.sleep(0.25)
        self.assertEqual(chat.buffer.text, "new chat draft")

    async def test_fifo_echo_dedup_and_attach_failure_restores_draft(self):
        class AttachFailHost(Host):
            def __init__(self):
                super().__init__()
                self.fail_attach = False

            def post(self, path, body, timeout=None):
                if urlsplit(path).path.rsplit("/", 1)[1] == "attach" and self.fail_attach:
                    raise RemoteError("upload failed")
                return super().post(path, body, timeout=timeout)

        host = AttachFailHost()
        chat = await self.open(host)
        # Rapid back-to-back sends before backend user echoes arrive must deduplicate in FIFO order
        chat.conversation.send = lambda text, files=(): None
        chat.send("first message")
        chat.send("second message")
        self.assertEqual(chat.echoed, ["first message", "second message"])
        before_count = len(self.printed)
        chat._agent_show({"event": "user", "text": "first message", "agent_chat": "main"})
        chat._agent_show({"event": "user", "text": "second message", "agent_chat": "main"})
        self.assertEqual(len(self.printed), before_count)
        self.assertEqual(chat.echoed, [])

        # Attachment upload failure raises -> triggers Wave 1 draft + chip restoration and drops echo
        chat.conversation = life_view.AgentChat(host, {"id": "default", "name": "default"}, "main")
        img = self.data / "fail.png"
        img.write_bytes(b"\x89PNG")
        chip = chat.attachments.image(str(img))
        shown = f"inspect {chip}"
        host.fail_attach = True
        chat.send("inspect", [str(img)], shown=shown)
        await self.until(lambda: chat.buffer.text == shown)
        self.assertEqual(chat.echoed, [])
        self.assertEqual(host.posted("say"), [])


if __name__ == "__main__":
    unittest.main()
