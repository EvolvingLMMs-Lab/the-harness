"""What an agent did, in the terminal chat: a line for each step once it is over, several reads in one, in its place among the messages; what goes on
turns above the input; and all that is known of each step is in the transcript. The host here gives what it is told to."""
import io
import time
import unittest
from urllib.parse import parse_qs, urlsplit

from helpers import in_language
from test_tui_recovery import chat as bare_chat

from harness.core.format import cells
from harness.tui import agent as life_view, steps as view
from harness.tui.chat import console
from harness.tui.line import Line

T = "/App/terminal"


def read(at, **more):
    return {"step": f"4.{at}", "path": f"/{at}.md", "program": "read", "files": [{"path": f"C:/w/{at}.md", "name": f"{at}.md"}], "state": "done", "time": 100.0 + at, "lines": 12, **more}


def run(at, command, **more):
    return {"step": f"4.{at}", "path": T, "program": "execute", "arguments": {"command": command}, "state": "done", "time": 100.0 + at, "exit_code": 0, **more}


def said(at, number):
    return {"step": f"4.{at}", "path": "/App/chat", "program": "send", "arguments": {}, "state": "done", "time": 100.0 + at, "seconds": 0.25, "said": f"/App/chat/harness:@user/{number}"}


def work(steps, state="in progress", **more):
    return {"work": 4, "time": 100.0, "ended": None if state == "in progress" else 120.0, "state": state, "steps": steps, **more}


class Host:
    """The routes of an agent that did these `works`."""

    def __init__(self, *works, records=(), **answers):
        self.works, self.records, self.answers, self.asked = list(works), list(records), answers, []

    def get(self, path):
        parts, query = urlsplit(path), {}
        name = parts.path.rsplit("/", 1)[1]
        query = {key: value[0] for key, value in parse_qs(parts.query).items()}
        if name == "chat":
            return {"records": [row for row in self.records if row["seq"] > int(query.get("after", 0))], "newest_seq": max((row["seq"] for row in self.records), default=0), "meta": {}}
        if name != "steps":
            return self.answers.get(name, {})
        self.asked.append(query)
        given = []
        for one in self.works:
            steps = [{field: value for field, value in step.items() if field != "output" or "whole" in query} for step in one["steps"]]
            if query.get("work") == str(one["work"]) and "after" in query:
                steps = steps[[step["step"] for step in steps].index(query["after"]) + 1:]
                one = {**one, "after": query["after"]}
            given.append({**one, "steps": steps} | ({"models": ["opus-5"]} if "whole" in query else {}))
        return {"works": given, "before": None}

    def post(self, path, body):
        return {"ok": True}


def printed(records):
    return [line for record in records for line, _ in life_view.lines(record)]


class StepsTests(unittest.TestCase):
    def reader(self, *works):
        host = Host(*works)
        return host, view.Steps(life_view.Client(host, "ada"))

    def test_a_step_is_a_line_with_what_became_of_it_and_reads_one_after_the_other_are_one(self):
        _, steps = self.reader(work([read(0), read(1), run(2, "npm test", state="failed", exit_code=1, reason="1 failed"), read(3),
                                     read(4, state="failed", lines=None, reason="there is no such file"), run(5, "npm test", lines=3)], "done"))
        steps.read({"chat": "main"})
        given = steps.next()
        self.assertEqual(printed(given), ["● Read 2", "● Run npm test", "  ⎿  Exit 1 · 1 failed", "● Read 3.md", "  ⎿  12 lines", "● Read 4.md", "  ⎿  there is no such file",
                                          "● Run npm test", "  ⎿  3 lines", "  ⎿  Worked for 20s · Read 4 · Ran 2"])
        self.assertEqual({style for record in given for line, style in life_view.lines(record) if "4.md" in line or "Exit 1" in line}, {"red"})
        self.assertEqual(in_language("zh", printed, given)[:3], ["● 读取 2", "● 执行 npm test", "  ⎿  退出码 1 · 1 failed"])
        self.assertEqual(steps.next(), [])

    def test_what_is_not_over_is_given_once_it_is(self):
        host, steps = self.reader(work([read(0), read(1)]))
        steps.read({"chat": "main"})
        self.assertEqual((steps.next(), view.doing({"step": None, "held": steps.held})), ([], "Read 2"))  # a third can follow
        host.works = [work([read(0), read(1), read(2), run(3, "make", state="in progress")])]
        steps.read({"chat": "main"})
        self.assertEqual((printed(steps.next()), view.doing({"step": steps.going_on()})), (["● Read 3"], "Run make"))
        host.works = [work([read(0), read(1), read(2), run(3, "make"), run(4, "ls", asked=f"{T}#7", state="refused")], "stopped")]
        steps.read({"chat": "main"})
        self.assertEqual({name: host.asked[-1].get(name) for name in ("record", "work", "after")}, {"record": "4", "work": "4", "after": "4.2"})
        self.assertEqual(printed(steps.next()), ["● Run make", "  ⎿  Exit 0", "● Run ls", "  ⎿  Refused", "  ⎿  Stopped · Worked for 20s · Read 3 · Ran 1 · Not done 1"])
        self.assertEqual((steps.going_on(), steps.asked()), (None, {(T, 7)}))
        steps.read({"chat": "main"})
        self.assertEqual((host.asked[-1].get("record"), steps.next()), ("5", []))

    def test_a_work_that_is_over_without_a_step_is_followed_by_others(self):
        for state, end in (("stopped", "  ⎿  Stopped · Worked for 20s"), ("failed", "  ⎿  Failed · Worked for 20s")):
            with self.subTest(state=state):
                host, steps = self.reader(work([], state))
                steps.read({"chat": "main"})
                self.assertEqual(printed(steps.next()), [end])
                host.works = [{**work([run(0, "make")], "done"), "work": 5}]
                steps.read({"chat": "main"})
                self.assertEqual((host.asked[-1].get("record"), printed(steps.next())), ("5", ["● Run make", "  ⎿  Exit 0", "  ⎿  Worked for 20s · Ran 1"]))

    def test_of_what_was_before_the_last_steps_are_given(self):
        _, steps = self.reader(work([run(at, f"c{at}") for at in range(250)], "failed", reason="no connection"))
        steps.read({"chat": "main"})
        shown = printed(steps.next(view.SHOWN))
        self.assertEqual((shown[0], shown[1], shown[-1], len(shown)), ("  150 earlier steps", "● Run c150", "  ⎿  Failed · Worked for 20s · Ran 250 · no connection", 202))
        self.assertEqual(steps.next(), [])

    def test_a_work_that_is_over_says_how_long_it_took_and_what_it_used_and_does_so_again_when_it_went_on(self):
        host, steps = self.reader(work([run(0, "make")], used={"input_tokens": 900, "output_tokens": 100}), {**work([said(1, 2)], "done"), "work": 5})
        steps.read({"chat": "main"})
        self.assertEqual((printed(steps.next()), steps.used()), (["● Run make", "  ⎿  Exit 0"], {"input_tokens": 900, "output_tokens": 100}))
        host.works = [work([run(0, "make")], "done", used={"input_tokens": 11000, "output_tokens": 1430})]
        steps.read({"chat": "main"})
        self.assertEqual((in_language("zh", printed, steps.next()), steps.used()), (["  ⎿  用时 20 秒 · 12.4k token · 执行 1"], None))  # the one that only said something has none
        steps.read({"chat": "main"})
        self.assertEqual(steps.next(), [])
        steps.works[4] = {**work([run(0, "make"), run(1, "ls")], "done", used={"input_tokens": 20000, "output_tokens": 2000}), "ended": 130.0}
        self.assertEqual(printed(steps.next())[-1], "  ⎿  Worked for 30s · 22k tokens · Ran 2")


class ConversationTests(unittest.TestCase):
    def conversation(self, host):
        return life_view.AgentChat(host, {"id": "ada", "name": "Ada"})

    def test_steps_and_messages_are_in_the_order_in_which_they_were(self):
        host = Host(work([]), records=[{"seq": 1, "event": "user", "text": "go", "time": 99.0, "from_owner": True}])
        conversation, cursor = self.conversation(host), [1]
        list(conversation._apply({"busy": True, "live": {"job": "wake", "since": 100.0, "work": 4, "made": 0}}, cursor))
        own = {"step": "4.3", "own_tool": "execute", "title": "ls", "input": {"command": "ls"}, "state": "done"}  # nothing says when
        host.works = [work([run(0, "a"), said(1, 2), own, run(4, "b", state="in progress")])]
        rows = list(conversation._apply({"records": [{"seq": 2, "event": "reply", "text": "half", "time": 101.1}], "busy": True,
                                         "live": {"job": "wake", "since": 100.0, "work": 4, "made": 3}}, cursor))
        self.assertEqual([row["event"] if row["event"] != "steps" else row["steps"][0]["step"] for row in rows], ["4.0", "reply", "4.3", "live_now"])
        self.assertEqual(in_language("zh", view.doing, conversation.live), "执行 b")

    def test_a_command_goes_on_after_the_model_and_is_told_when_it_is_over(self):
        host = Host(work([run(0, "make", state="in progress", exit_code=None)]), life={"state": "running"}, chats={"chats": []})
        conversation = self.conversation(host)
        list(conversation._apply({"busy": False, "live": None}, [0]))
        self.assertEqual((conversation.status, conversation.live["step"]["step"]), ("IDLE", "4.0"))
        chat = bare_chat(conversation=conversation, status="IDLE", identity={"id": "ada"}, live=conversation.live)
        self.assertTrue(chat._busy())
        text = "".join(text for _, text in chat._working())
        self.assertIn("Run make", text)
        self.assertNotIn("interrupt", text)
        host.works = [work([run(0, "make")], "done")]
        rows = list(conversation._look({}))
        self.assertEqual((printed([row for row in rows if row["event"] == "steps"]), conversation.live), (["● Run make", "  ⎿  Exit 0"], None))

    def test_a_command_that_is_allowed_after_the_model_is_told(self):
        """The work is over while the request waits, and nothing new is in the conversation once that is answered."""
        waiting = run(0, "make", program="request", asked=f"{T}#7", state="waiting", exit_code=None)
        host = Host(work([waiting], "done"), life={"state": "running"}, chats={"chats": []})
        conversation = self.conversation(host)
        list(conversation._apply({"busy": False, "live": None}, [0]))
        host.works = [work([{**waiting, "state": "in progress"}])]
        self.assertEqual([row["live"]["step"]["step"] for row in conversation._look({}) if row["event"] == "live_now"], ["4.0"])
        host.works = [work([{**waiting, "state": "done", "exit_code": 0}], "done")]
        self.assertEqual(printed([row for row in conversation._look({}) if row["event"] == "steps"]), ["● Run make", "  ⎿  Exit 0"])

    def test_a_request_that_is_a_step_is_not_told_beside_it(self):
        request = {"object": T, "number": 7, "program": "execute", "arguments": {"command": "make"}, "state": "allowed", "time": 100.0, "answered": 101.0}
        other = {**request, "number": 8, "state": "refused", "arguments": {"command": "other"}}
        host = Host(work([run(0, "make", program="request", asked=f"{T}#7", state="in progress", exit_code=None)]), consent={"requests": [], "answered": []})
        conversation = self.conversation(host)
        list(conversation._apply({}, [0]))
        host.answers["consent"] = {"requests": [], "answered": [request, other]}
        self.assertEqual([row["number"] for row in conversation._apply({}, [0]) if row["event"] == "request"], [8])

    def test_the_transcript_has_all_of_each_step(self):
        steps = [read(3, state="failed", lines=None, reason="no object '/3.md'", why="no file"), read(0, output="one\ntwo", lines=2), run(1, "npm test", output="ok\n1 failed", state="failed", exit_code=1, reason="1 failed", seconds=2.5)]
        host = Host(work(steps), records=[{"seq": 1, "event": "user", "text": "go", "time": 99.0, "from_owner": True}])
        conversation = self.conversation(host)
        chat = bare_chat(conversation=conversation, seen=[])
        conversation.steps.whole = True
        chat._transcript_records = conversation.transcript_records()
        clock = time.strftime("%H:%M:%S", time.localtime(101.0))
        text = chat.transcript_text()
        for line in ("● Read 0.md", "/0.md read", "one", f"{clock}  ● Run npm test", f"{T} execute", "command: npm test", "2.5s · opus-5", "⎿  Exit 1 · 1 failed", "ok", "⎿  File does not exist", "no object '/3.md'"):
            self.assertIn(line, text)
        self.assertEqual(printed([row for row in chat._transcript_records if "steps" in row][:1]), ["● Read 3.md", "  ⎿  File does not exist"])  # on the screen it is said once, for a person
        conversation.steps.read(conversation.at)
        chat.seen += conversation.steps.next()
        host.works[0]["steps"].append(run(2, "npm run build", output="built"))
        conversation.steps.read(conversation.at)
        chat.seen += conversation.steps.next()  # one that was over while the transcript is open
        text = chat.transcript_text()
        self.assertEqual((text.count("npm run build"), text.count("command: npm test"), "built" in text), (2, 1, True))

    def test_in_the_transcript_what_is_on_the_screen_too_is_there_once_in_its_place(self):
        host = Host(work([run(0, "make", output="ok")], "stopped"), records=[{"seq": 1, "event": "user", "text": "go", "time": 99.0, "from_owner": True},
                                                                              {"seq": 2, "event": "user", "text": "go on", "time": 130.0, "from_owner": True}])
        conversation = self.conversation(host)
        seen = [*host.records, *conversation._apply({}, [2])]
        chat = bare_chat(conversation=conversation, seen=seen)
        chat._transcript_records = conversation.transcript_records()
        text = chat.transcript_text()
        self.assertEqual((text.count("Stopped"), text.index("Stopped") < text.index("go on")), (1, True))

    def test_the_transcript_has_what_a_work_used(self):
        used = {"input_tokens": 12000, "cached_tokens": 9800, "output_tokens": 430, "context_tokens": 76000, "context_window": 200000, "context_share": 0.38}
        host = Host(work([run(0, "make")], "done", used=used))
        conversation = self.conversation(host)
        seen = conversation._apply({}, [0])
        chat = bare_chat(conversation=conversation, seen=list(seen))
        host.works = [{**work([run(0, "make")], "done", used={**used, "output_tokens": 2430}), "ended": 130.0}]  # it went on since
        chat._transcript_records = conversation.transcript_records()
        text = chat.transcript_text()
        for line in ("⎿  Worked for 30s · 14.4k tokens", "Tokens in total: Input 12k · of which cached 9.8k · Output 2.4k", "Context at the end: 76k / 200k · 38%"):
            self.assertIn(line.removeprefix("⎿  "), text)
        self.assertEqual(text.count("Worked for"), 1)

    def test_what_is_used_grows_while_it_works_and_the_status_line_has_the_context_if_there_is_room(self):
        used = {"input_tokens": 3000, "output_tokens": 200, "context_tokens": 3200, "context_window": 10000, "context_share": 0.32}
        conversation = self.conversation(Host(work([run(0, "make", state="in progress", exit_code=None)], used=used)))
        list(conversation._apply({"busy": True, "live": {"job": "wake", "since": 100.0, "work": 4, "made": 0}}, [0]))
        chat = bare_chat(conversation=conversation, status="RUNNING", identity={"id": "ada", "name": "Ada"}, live=conversation.live, model="vendor/a-model-with-a-long-name", model_options=None, requests=[], elsewhere=0)
        self.assertIn(" · 3.2k tokens", "".join(text for _, text in chat._working()))
        full = "Ada (ada) · vendor/a-model-with-a-long-name"
        for columns, shown in ((120, f"{full} · Last context 32%"), (80, full)):
            with self.subTest(columns=columns):
                chat._columns = lambda columns=columns: columns
                self.assertEqual("".join(text for _, text in chat._status()).strip(), shown)

    def test_a_line_that_is_too_long_goes_on_under_its_text(self):
        def rows(text, width):
            stream = io.StringIO()
            console(None, file=stream, width=width).print(Line(text, style="dim"))
            shown = stream.getvalue().rstrip("\n").split("\n")
            self.assertEqual([row.rstrip() for row in Line(text).wrap(console(None), width)], [row.rstrip() for row in shown])  # the transcript breaks it as the chat does
            self.assertLessEqual(max(map(cells, shown)), width)
            return [row.rstrip() for row in shown]

        ended = "  ⎿  用时 24 秒 · 44.6k token · 读取 3 · 搜索 1 · 修改 3 · 执行 3 · 网页 1 · 记忆 1"
        self.assertEqual(rows(ended, 120), [ended])
        self.assertEqual(rows(ended, 80), ["  ⎿  用时 24 秒 · 44.6k token · 读取 3 · 搜索 1 · 修改 3 · 执行 3 · 网页 1 ·", "     记忆 1"])
        self.assertEqual(rows("● Run make all\n  ⎿  Exit 1 · it is broken", 18), ["● Run make all", "  ⎿  Exit 1 · it", "     is broken"])
        self.assertEqual(rows("13:49:11  Worked for 24s · Read 3\n          ⎿  14 lines of it", 26), ["13:49:11  Worked for 24s ·", "          Read 3", "          ⎿  14 lines of", "             it"])
        self.assertEqual(rows("  ⎿  one two", 8), ["  ⎿  one", "two"])
        self.assertEqual(rows("\none\n\ntwo", 20), ["", "one", "", "two"])


if __name__ == "__main__":
    unittest.main()
