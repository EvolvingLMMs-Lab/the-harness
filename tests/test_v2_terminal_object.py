"""Ghost Bot v2 Wave 2C: the Terminal world object (wave2_contracts.md Frozen v1.5 section 4).

Runs real subprocesses (this interpreter) in a real personal root, against the real Wave 1 kernel
(SharedSubstrate, EventTopologyGraph, ObjectiveBroadcastField).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for sub in ("src", "packages/agent", "tests"):
    if str(REPO / sub) not in sys.path:
        sys.path.insert(0, str(REPO / sub))

import harness_agent.places.terminal_object as terminal_object
from declared_action_checks import check_calls, check_form
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.terminal_object import TerminalWorldObject
from harness_agent.places.world_kernel import WorldKernel
from harness_agent.places.world_substrate import (
    DeclaresActions,
    BoundaryViolationError,
    SharedSubstrate,
    follow_ups,
    world_writes,
    write_follow_up_counts,
)

T0 = 1_800_000_000.0
WAKE = {"kind": "wake", "ref_id": "wake-1"}
PY = sys.executable
PROGRAM = Path(PY).name.lower()


class Clock:
    def __init__(self) -> None:
        self.t = T0

    def __call__(self) -> float:
        return self.t


class World:
    def __init__(self, root: Path, *, mounted: tuple[Path, ...] = ()) -> None:
        self.root, self.clock = root, Clock()
        self.sub = SharedSubstrate(root / "me", mounted_roots=mounted, persist_dir=root / "state", clock=self.clock)
        self.etg, self.obf = EventTopologyGraph(), ObjectiveBroadcastField()
        self.sub.subscribe(self.etg.ingest_event)
        self.sub.subscribe(self.obf.ingest_event)
        self.term = self.make_terminal()
        self.sub.register_object(self.term)
        self.obf.register_prior(self.term.spec())

    def make_terminal(self) -> TerminalWorldObject:
        return TerminalWorldObject(self.sub, state_path=self.root / "state" / "terminal.json", clock=self.clock)

    def write(self, rel: str, text: str) -> None:
        (self.sub.personal_root / rel).write_text(text, encoding="utf-8")

    def uri(self, rel: str) -> str:
        return self.sub.resolve_uri(self.sub.personal_root / rel).as_uri()

    def disk_events(self) -> list[dict]:
        lines = (self.root / "state" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]


def py(code: str) -> list[str]:
    return [PY, "-c", code]


def wait_for(gate: str, code: str = "pass", then: str = "") -> list[str]:
    """A program that waits for the file `gate`, runs `code`, and with `then` waits for that file too."""
    wait = "\nwhile not os.path.exists({!r}): time.sleep(0.02)\n"
    return py("import os, time" + wait.format(gate) + code + (wait.format(then) if then else ""))


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.worlds: list[World] = []

    def world(self, **kw) -> World:
        w = World(self.root / f"w{len(self.worlds)}", **kw)
        self.worlds.append(w)
        return w

    def tearDown(self) -> None:
        for w in self.worlds:
            w.term.close()
        self._tmp.cleanup()


class CommandTests(Base):
    def test_run_command_reports_exit_stdout_and_created_files_as_canonical_uris(self) -> None:
        w = self.world()
        receipt = w.term.act("opus", "run_command",
                             {"argv": py("import pathlib; pathlib.Path('out').mkdir(); "
                                         "pathlib.Path('out/plot.html').write_text('<h1>x</h1>'); print('made it')"),
                              "target_ids": ["https://example.org/paper"]}, caused_by=WAKE)
        created = w.uri("out/plot.html")
        self.assertTrue(receipt.ok, receipt.error)
        self.assertEqual(receipt.data["exit_code"], 0)
        self.assertIn("made it", receipt.data["stdout_excerpt"])
        self.assertEqual(receipt.data["file_diff"], {"created": [created], "modified": [], "deleted": []})
        self.assertEqual(receipt.data["cwd"], w.sub.personal_root.as_uri())
        self.assertTrue(receipt.data["action_key"].startswith(f"run_command:{PROGRAM}:"))
        ev = w.disk_events()[-1]
        self.assertEqual((ev["kind"], ev["action"], ev["actor_id"], ev["source_id"], ev["action_kind"]),
                         ("object.invoked", "run_command", "opus", "terminal", "object.invoked:run_command"))
        self.assertEqual(ev["caused_by"], WAKE)
        self.assertEqual(ev["uris"], [created])
        self.assertEqual(ev["target_ids"], ["https://example.org/paper", created])  # refs never pose as uris
        for key in ("command", "cwd", "exit_code", "ts", "stdout_excerpt", "stderr_excerpt", "file_diff"):
            self.assertIn(key, ev["payload"]["data"])
        self.assertEqual(w.sub.get_event(ev["seq"]).payload["data"]["file_diff"]["created"], [created])

    def test_nonzero_exit_modified_and_deleted_files(self) -> None:
        w = self.world()
        (w.sub.personal_root / "keep.txt").write_text("a", encoding="utf-8")
        (w.sub.personal_root / "gone.txt").write_text("b", encoding="utf-8")
        receipt = w.term.act("opus", "run_command", {"argv": py(
            "import os, sys; open('keep.txt', 'a').write('more'); os.remove('gone.txt'); "
            "sys.stderr.write('boom'); sys.exit(3)")}, caused_by=WAKE)
        self.assertFalse(receipt.ok)
        self.assertEqual((receipt.data["exit_code"], receipt.error), (3, "exit code 3"))
        self.assertIn("boom", receipt.data["stderr_excerpt"])
        self.assertEqual(receipt.data["file_diff"],
                         {"created": [], "modified": [w.uri("keep.txt")],
                          "deleted": [(w.sub.personal_root / "gone.txt").as_uri()]})
        self.assertFalse(w.disk_events()[-1]["payload"]["ok"])

    def test_shell_command_and_cwd_inside_the_root(self) -> None:
        w = self.world()
        (w.sub.personal_root / "sub").mkdir()
        receipt = w.term.act("opus", "run_command", {"command": "echo hello-terminal", "cwd": "sub"}, caused_by=WAKE)
        self.assertTrue(receipt.ok, receipt.error)
        self.assertIn("hello-terminal", receipt.data["stdout_excerpt"])
        self.assertEqual(receipt.data["cwd"], (w.sub.personal_root / "sub").as_uri())
        self.assertTrue(receipt.data["action_key"].startswith("run_command:echo:"))

    def test_timeout_kills_the_process_tree(self) -> None:
        w = self.world()
        started = time.monotonic()
        receipt = w.term.act("opus", "run_command",
                             {"argv": py("import subprocess, sys, time; "
                                         f"subprocess.Popen([{PY!r}, '-c', 'import time; time.sleep(30)']); time.sleep(30)"),
                              "timeout_s": 1.0}, caused_by=WAKE)
        self.assertLess(time.monotonic() - started, 20)
        self.assertFalse(receipt.ok)
        self.assertTrue(receipt.data["timed_out"])
        self.assertEqual(receipt.outcome_key, "timeout")

    def test_file_actions(self) -> None:
        w = self.world()
        first = w.term.act("opus", "write_file", {"path": "notes/idea.md", "content": "# idea\n"}, caused_by=WAKE)
        uri = w.uri("notes/idea.md")
        self.assertEqual(first.data["file_diff"]["created"], [uri])
        self.assertEqual(first.data["action_key"], f"write_file:{uri}")
        second = w.term.act("opus", "write_file", {"path": uri, "content": "# idea v2\n"}, caused_by=WAKE)
        self.assertEqual(second.data["file_diff"]["modified"], [uri])
        read = w.term.act("opus", "read_file", {"path": "notes/idea.md"}, caused_by=WAKE)
        self.assertEqual(read.data["text"], "# idea v2\n")
        listing = w.term.act("opus", "list_files", {"path": "notes"}, caused_by=WAKE)
        self.assertEqual([e["name"] for e in listing.data["entries"]], ["idea.md"])
        self.assertEqual([e["uris"] for e in w.disk_events()[-4:-2]], [[uri], [uri]])

    def test_actions_that_leave_files_declare_them_and_reading_declares_nothing(self) -> None:
        w = self.world()
        note, made = w.uri("notes/idea.md"), w.uri("out.txt")
        first = w.term.act("opus", "write_file", {"path": "notes/idea.md", "content": "v1"}, caused_by=WAKE)
        self.assertEqual(first.data["wrote"], [note])  # created
        self.assertNotIn("wrote_in", first.data)
        again = w.term.act("opus", "write_file", {"path": "notes/idea.md", "content": "v2"}, caused_by=WAKE)
        self.assertEqual(again.data["wrote"], [note])  # modified
        ran = w.term.act("opus", "run_command", {"argv": py(
            "open('out.txt', 'w').write('x'); open('notes/idea.md', 'a').write('!')")}, caused_by=WAKE)
        self.assertEqual(ran.data["wrote"], [made, note])  # created, then modified
        (w.sub.personal_root / "old.txt").write_text("x", encoding="utf-8")
        for action, args in (("run_command", {"argv": py("print('nothing left')")}),
                             ("run_command", {"argv": py("import os; os.remove('old.txt')")}),
                             ("read_file", {"path": "notes/idea.md"}), ("list_files", {"path": "notes"}),
                             ("write_file", {"path": "notes", "content": "not a file"})):
            with self.subTest(action=action, args=args):
                self.assertNotIn("wrote", w.term.act("opus", action, args, caused_by=WAKE).data)
        self.assertEqual([e["payload"]["data"].get("wrote") for e in w.disk_events()[-8:-5]],
                         [[note], [note], [made, note]])

    def test_reading_a_file_declares_it_as_used_and_no_other_action_declares_use(self) -> None:
        w = self.world()
        uri = w.uri("notes/idea.md")
        w.term.act("opus", "write_file", {"path": "notes/idea.md", "content": "v1"}, caused_by=WAKE)
        read = w.term.act("opus", "read_file", {"path": "notes/idea.md"}, caused_by=WAKE)
        self.assertEqual(read.data["used"], [uri])
        self.assertNotIn("wrote", read.data)
        started = w.term.act("opus", "start_background", {"argv": py("import time; time.sleep(60)")}, caused_by=WAKE)
        for action, args in (("write_file", {"path": "notes/idea.md", "content": "v2"}),  # overwriting is not using
                             ("run_command", {"argv": py("print(open('notes/idea.md').read())")}),  # cannot know
                             ("run_command", {"argv": py("open('notes/idea.md', 'a').write('!')")}),
                             ("list_files", {"path": "notes"}),
                             ("poll_background", {"proc_id": started.data["proc_id"]}),
                             ("stop_background", {"proc_id": started.data["proc_id"]}),
                             ("read_file", {"path": "notes/missing.md"})):
            with self.subTest(action=action, args=args):
                self.assertNotIn("used", w.term.act("opus", action, args, caused_by=WAKE).data)
        self.assertNotIn("used", started.data)

    def test_the_writer_rewriting_its_file_in_a_later_burst_has_not_used_it_and_reading_it_has(self) -> None:
        w = self.world()
        later = {"kind": "wake", "ref_id": "wake-2"}
        w.term.act("opus", "write_file", {"path": "plan.md", "content": "v1"}, caused_by=WAKE)
        (write,) = world_writes(w.sub.events_since())
        w.term.act("opus", "write_file", {"path": "plan.md", "content": "v2"}, caused_by=later)
        w.term.act("opus", "run_command", {"argv": py("open('plan.md', 'a').write('!')")}, caused_by=later)
        w.term.act("opus", "list_files", {}, caused_by=later)
        self.assertEqual(follow_ups(w.sub.events_since(), write.event), ())
        w.term.act("opus", "read_file", {"path": "plan.md"}, caused_by=later)
        read = w.sub.events_since()[-1]
        self.assertEqual(follow_ups(w.sub.events_since(), write.event), ())  # read, but it has led nowhere yet
        w.term.act("opus", "write_file", {"path": "summary.md", "content": "from the plan"}, caused_by=later)
        self.assertEqual(follow_ups(w.sub.events_since(), write.event), ())  # left something nobody has picked up
        w.term.act("sonnet", "read_file", {"path": "summary.md"}, caused_by={"kind": "wake", "ref_id": "wake-s"})
        self.assertEqual(follow_ups(w.sub.events_since(), write.event), (read,))

    def test_a_failing_command_still_declares_the_files_it_wrote(self) -> None:
        w = self.world()
        receipt = w.term.act("opus", "run_command", {"argv": py(
            "import sys; open('half.txt', 'w').write('x'); sys.exit(3)")}, caused_by=WAKE)
        self.assertFalse(receipt.ok)
        self.assertEqual(receipt.data["wrote"], [w.uri("half.txt")])
        self.assertEqual(write_follow_up_counts(w.sub.events_since()), {"terminal": (1, 0)})

    def test_a_command_that_times_out_still_declares_what_it_wrote(self) -> None:
        w = self.world()
        receipt = w.term.act("opus", "run_command", {"argv": py(
            "import time; open('half.txt', 'w').write('x'); time.sleep(60)"), "timeout_s": 3.0}, caused_by=WAKE)
        self.assertTrue(receipt.data["timed_out"])
        self.assertFalse(receipt.ok)
        self.assertEqual(receipt.data["wrote"], [w.uri("half.txt")])

    def test_references_the_caller_gives_are_not_declared_as_used_by_any_action(self) -> None:
        w = self.world()
        w.write("main", "a file that only happens to be called like an id")
        cites = ["main", "https://example.org/paper", w.uri("main")]
        read = py("open('main').read()")  # what a command reads by itself stays unknown
        for action, args in (("write_file", {"path": "plan.md", "content": "p"}), ("run_command", {"argv": read}),
                             ("start_background", {"argv": read})):
            with self.subTest(action=action):
                through_act = w.term.act("opus", action, {**args, "target_ids": cites}, caused_by=WAKE)
                direct = w.sub.invoke_object("opus", "terminal", action, {**args, "target_ids": cites}, caused_by=WAKE)
                self.assertTrue(through_act.ok and direct.ok, (through_act.error, direct.error))
                self.assertNotIn("used", through_act.data)
                self.assertNotIn("used", direct.data)
        own = w.uri("plan.md")
        rewritten = w.term.act("opus", "write_file", {"path": "plan.md", "content": "q", "target_ids": [own, "plan.md"]},
                               caused_by=WAKE)
        self.assertEqual(rewritten.data["wrote"], [own])
        self.assertNotIn("used", rewritten.data)
        self.assertEqual(w.term.act("opus", "read_file", {"path": "main"}, caused_by=WAKE).data["used"], [w.uri("main")])

    def test_a_malformed_reference_is_refused(self) -> None:
        w = self.world()
        with self.assertRaises(ValueError):
            w.term.act("opus", "write_file", {"path": "x.md", "content": "x", "target_ids": ["a\x00b"]}, caused_by=WAKE)
        self.assertFalse((w.sub.personal_root / "x.md").exists())
        refused = w.sub.invoke_object("opus", "terminal", "start_background",
                                      {"argv": py("pass"), "target_ids": ["a\x00b"]}, caused_by=WAKE)
        self.assertFalse(refused.ok)
        self.assertEqual(w.term.view("opus")["background"], {})

    def test_a_file_written_under_another_authorized_root_is_not_reported(self) -> None:
        mounted = self.root / "workspace"
        mounted.mkdir()
        w = self.world(mounted=(mounted,))
        target = mounted / "report.txt"
        receipt = w.term.act("opus", "run_command", {"argv": py(
            f"open({str(target)!r}, 'w').write('x'); open('here.txt', 'w').write('y')")}, caused_by=WAKE)
        self.assertTrue(receipt.ok, receipt.error)
        self.assertTrue(target.exists())
        self.assertEqual(receipt.data["cwd"], w.sub.personal_root.as_uri())
        self.assertEqual(receipt.data["wrote"], [w.uri("here.txt")])
        self.assertEqual(receipt.data["file_diff"]["created"], [w.uri("here.txt")])

    def test_writing_the_content_that_is_already_there_declares_nothing(self) -> None:
        w = self.world()
        note = {"path": "idea.md", "content": "# id\u00e9e\nline two\r\n"}
        first = w.term.act("opus", "write_file", note, caused_by=WAKE)
        self.assertEqual(first.data["wrote"], [w.uri("idea.md")])
        same = w.term.act("opus", "write_file", note, caused_by=WAKE)
        self.assertTrue(same.ok, same.error)
        self.assertNotIn("wrote", same.data)
        self.assertEqual(same.outcome_key, "modified")  # what the second reading measures stays as it was
        self.assertEqual(write_follow_up_counts(w.sub.events_since()), {"terminal": (1, 0)})
        other = w.term.act("opus", "write_file", {**note, "content": "else"}, caused_by=WAKE)
        self.assertEqual(other.data["wrote"], [w.uri("idea.md")])
        empty = w.term.act("opus", "write_file", {"path": "empty.txt", "content": ""}, caused_by=WAKE)
        self.assertEqual(empty.data["wrote"], [w.uri("empty.txt")])  # a new file, though it holds nothing

    def test_a_file_is_followed_up_when_a_later_burst_reads_it_not_by_the_burst_that_wrote_it(self) -> None:
        w = self.world()
        w.term.act("opus", "write_file", {"path": "plan.md", "content": "v1"}, caused_by=WAKE)
        w.term.act("opus", "read_file", {"path": "plan.md"}, caused_by=WAKE)  # the same wake
        w.term.act("opus", "write_file", {"path": "draft.md", "content": "from the plan"}, caused_by=WAKE)
        w.term.act("sonnet", "read_file", {"path": "draft.md"}, caused_by={"kind": "wake", "ref_id": "wake-s1"})
        plan, draft = world_writes(w.sub.events_since())
        self.assertEqual((plan.wrote, plan.wrote_in, plan.first_follow_up), ((w.uri("plan.md"),), "", None))
        self.assertIsNotNone(draft.first_follow_up)
        later = {"kind": "wake", "ref_id": "wake-2"}
        w.term.act("opus", "read_file", {"path": "plan.md"}, caused_by=later)
        read = w.sub.events_since()[-1]
        w.term.act("opus", "write_file", {"path": "report.md", "content": "from the plan"}, caused_by=later)
        w.term.act("sonnet", "read_file", {"path": "report.md"}, caused_by={"kind": "wake", "ref_id": "wake-s2"})
        plan = world_writes(w.sub.events_since())[0]
        self.assertEqual((plan.first_follow_up, plan.followed_since), (read, w.sub.events_since()[-1]))

    def test_malformed_requests_are_recorded_and_run_nothing(self) -> None:
        w = self.world()
        for action, args in (("run_command", {}), ("run_command", {"argv": []}), ("run_command", {"argv": "ls"}),
                             ("run_command", {"argv": py("1"), "timeout_s": 0}),
                             ("write_file", {"path": "x.txt"}), ("read_file", {"path": "missing.txt"}),
                             ("poll_background", {"proc_id": "proc-9"}), ("format_disk", {})):
            with self.subTest(action=action, args=args):
                receipt = w.term.act("opus", action, args, caused_by=WAKE)
                self.assertFalse(receipt.ok)
                self.assertTrue(receipt.error)
        self.assertEqual(w.term.view("")["commands_run"], 0)
        self.assertFalse((w.sub.personal_root / "x.txt").exists())


class BoundaryTests(Base):
    def vectors(self, w: World, outside: Path) -> list[str]:
        (outside / "secret.txt").write_text("s", encoding="utf-8")
        vs = [str(outside), outside.as_uri(), "..", "../..", "sub/../../outside", str(outside / "secret.txt"),
              "file://evil.example/share", outside.as_uri() + "?q=1", outside.as_uri() + "#f",
              "\\\\server\\share", "//server/share", "\\\\?\\C:\\", "\\\\.\\PhysicalDrive0", "CON", "nul",
              "aux.txt", "COM1", "LPT1.txt", "notes.txt:stream", "C:notes", "javascript:alert(1)",
              "https://example.org/", "", "a\x00b", "\\Windows" if os.name == "nt" else "/etc"]
        link = w.sub.personal_root / "escape"
        try:
            os.symlink(outside, link, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        return [*vs, "escape", "escape/secret.txt"]

    def test_every_escape_raises_before_anything_runs(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        w = self.world()
        marker = w.sub.personal_root / "ran.txt"
        n_events = len(w.disk_events())
        vectors = self.vectors(w, outside)
        self.assertGreaterEqual(len(vectors), 20)
        mark = py(f"open({str(marker)!r}, 'w').write('x')")
        for v in vectors:
            for action, args in (("run_command", {"argv": mark, "cwd": v}), ("start_background", {"argv": mark, "cwd": v}),
                                 ("write_file", {"path": v, "content": "x"}), ("read_file", {"path": v}),
                                 ("list_files", {"path": v})):
                if action in ("run_command", "start_background") and v in ("escape/secret.txt",):
                    continue  # a file is not a cwd; covered by the file actions
                with self.subTest(vector=v, action=action), self.assertRaises((BoundaryViolationError, ValueError)):
                    w.term.act("opus", action, args, caused_by=WAKE)
        self.assertFalse(marker.exists())
        self.assertEqual(len(w.disk_events()), n_events)
        self.assertEqual((outside / "secret.txt").read_text(encoding="utf-8"), "s")
        self.assertEqual(w.term.view("opus")["background"], {})

    def test_cwd_escapes_raise_boundary_violation_specifically(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        w = self.world()
        for v in (str(outside), "..", "escape", "\\\\server\\share", "file://evil.example/x"):
            if v == "escape":
                self.vectors(w, outside)
            with self.subTest(cwd=v), self.assertRaises(BoundaryViolationError):
                w.term.invoke("opus", "run_command", {"argv": py("1"), "cwd": v})

    def test_mounted_workspace_is_authorized(self) -> None:
        mount = self.root / "workspace"
        mount.mkdir()
        w = self.world(mounted=(mount,))
        receipt = w.term.act("opus", "run_command", {"argv": py("open('built.txt', 'w').write('y')"), "cwd": str(mount)},
                             caused_by=WAKE)
        self.assertEqual(receipt.data["file_diff"]["created"],
                         [Path(os.path.realpath(mount / "built.txt")).as_uri()])

    def test_invalid_cause_has_no_side_effect(self) -> None:
        w = self.world()
        marker = w.sub.personal_root / "ran.txt"
        n_events = len(w.disk_events())
        for bad in ("self_wake", {"kind": "dream", "ref_id": "x"}, {"kind": "wake"}, {"kind": "timer", "ref_id": "t"}):
            with self.subTest(caused_by=bad), self.assertRaises(ValueError):
                w.sub.invoke_object("opus", "terminal", "run_command",
                                    {"argv": py(f"open({str(marker)!r}, 'w').write('x')")}, caused_by=bad)
        for bad in ({}, None):
            with self.subTest(act_caused_by=bad), self.assertRaises(ValueError):
                w.term.act("opus", "write_file", {"path": "ran.txt", "content": "x"}, caused_by=bad)
        self.assertFalse(marker.exists())
        self.assertEqual(len(w.disk_events()), n_events)
        self.assertEqual(w.term.view("")["commands_run"], 0)


# Windows-shaped anchors that POSIX `Path` reads as plain relative names.
FOREIGN_ANCHORS = ("\\\\server\\share", "\\\\server\\share\\x.txt", "//server/share", "\\\\.\\PhysicalDrive0",
                   "\\\\?\\C:\\x.txt", "\\\\.\\pipe\\p", "C:notes", "C:\\Windows\\x.txt", "c:/Windows/x.txt", "\\Windows")


class PlatformIndependentAnchorTests(Base):
    """The anchor decision reads the string, not the host's `Path`; both platforms are checked on any host."""

    def test_decision_on_both_platforms(self) -> None:
        for v in FOREIGN_ANCHORS:
            with self.subTest(vector=v, platform="posix"):
                self.assertIsNotNone(terminal_object.anchor_violation(v, windows=False))
        for v in ("\\\\server\\share", "//server/share", "\\\\.\\PhysicalDrive0", "\\\\?\\C:\\x.txt", "C:notes",
                  "\\Windows", "/etc"):
            with self.subTest(vector=v, platform="windows"):
                self.assertIsNotNone(terminal_object.anchor_violation(v, windows=True))
        for v, windows in (("C:\\Users\\x.txt", True), ("c:/Users/x.txt", True), ("/home/x.txt", False)):
            with self.subTest(absolute=v):
                self.assertIsNone(terminal_object.anchor_violation(v, windows=windows))
        for v in ("x.txt", "demo/plot.html", "sub/../x.txt", "a b/c.txt", ".hidden", ".."):
            for windows in (True, False):
                with self.subTest(relative=v, windows=windows):
                    self.assertIsNone(terminal_object.anchor_violation(v, windows=windows))

    def test_candidate_joins_only_relative_names(self) -> None:
        cwd = self.root / "cwd"
        self.assertEqual(terminal_object.file_candidate("a/b.txt", cwd, windows=False), f"{cwd}{os.sep}a/b.txt")
        self.assertEqual(terminal_object.file_candidate("/srv/x", cwd, windows=False), "/srv/x")
        self.assertEqual(terminal_object.file_candidate("C:\\x", cwd, windows=True), "C:\\x")
        self.assertEqual(terminal_object.file_candidate("file:///x", cwd, windows=False), "file:///x")

    def test_posix_host_refuses_windows_anchors_before_anything_runs(self) -> None:
        # Simulates the Linux CI failure on this host: the platform flag flips to POSIX, so the old
        # `Path.is_absolute()` join would have turned each vector into a file under the cwd.
        w = self.world()
        before = sorted(p.name for p in w.sub.personal_root.rglob("*"))
        n_events = len(w.disk_events())
        saved = terminal_object._ON_WINDOWS
        terminal_object._ON_WINDOWS = False
        try:
            for v in FOREIGN_ANCHORS:
                for action, args in (("write_file", {"path": v, "content": "x"}), ("read_file", {"path": v}),
                                     ("list_files", {"path": v}), ("run_command", {"argv": py("1"), "cwd": v})):
                    with self.subTest(vector=v, action=action), self.assertRaises(BoundaryViolationError):
                        w.term.invoke("opus", action, args)
            receipt = w.term.act("opus", "write_file", {"path": "notes/ok.txt", "content": "y"}, caused_by=WAKE)
        finally:
            terminal_object._ON_WINDOWS = saved
        self.assertTrue(receipt.ok, receipt.error)
        self.assertEqual(sorted(p.name for p in w.sub.personal_root.rglob("*")), sorted([*before, "notes", "ok.txt"]))
        self.assertEqual(len(w.disk_events()), n_events + 1)
        self.assertEqual(w.term.view("")["commands_run"], 0)


class BackgroundTests(Base):
    def test_a_background_exit_is_exogenous_with_its_file_diff(self) -> None:
        w = self.world()
        started = w.term.act("opus", "start_background",
                             {"argv": py("import time; time.sleep(0.3); open('result.csv', 'w').write('1,2'); "
                                         "raise SystemExit(3)"), "target_ids": ["thought-4"]}, caused_by=WAKE)
        proc_id = started.data["proc_id"]
        start_ev = w.sub.events_since()[-1]
        self.assertEqual(start_ev.action, "start_background")
        self.assertNotIn("wrote", started.data)  # nothing is left yet when the process has only been started
        record = w.term.join_background(proc_id, timeout=20)
        self.assertEqual((record["status"], record["exit_code"]), ("exited", 3))
        ev = w.disk_events()[-1]
        self.assertEqual((ev["kind"], ev["action"], ev["actor_id"], ev["action_kind"]),
                         ("object.exogenous", "", "", "object.exogenous"))
        # Nobody acted for it, and it was caused by the record of its start: the records say whose it was.
        self.assertEqual(ev["caused_by"], {"kind": "event", "ref_id": start_ev.event_id})
        self.assertNotIn("used", ev["payload"]["data"])
        self.assertEqual(ev["payload"]["proc_id"], proc_id)
        self.assertEqual(ev["payload"]["data"]["wrote"], [w.uri("result.csv")])
        self.assertEqual(ev["payload"]["exogenous_kind"], "bg_exit")
        self.assertEqual(ev["payload"]["data"]["exit_code"], 3)
        self.assertEqual(ev["payload"]["file_diff"]["created"], [w.uri("result.csv")])
        self.assertEqual(ev["uris"], [w.uri("result.csv")])
        self.assertEqual(ev["target_ids"], [w.uri("result.csv"), "thought-4"])
        polled = w.term.act("opus", "poll_background", {"proc_id": proc_id}, caused_by=WAKE)
        self.assertEqual((polled.data["status"], polled.data["exit_code"]), ("exited", 3))

    def test_a_background_exit_is_the_doing_of_the_agent_that_started_it(self) -> None:
        w = self.world()
        w.term.act("opus", "write_file", {"path": "plan.md", "content": "v1"}, caused_by=WAKE)
        mine = w.sub.events_since()[-1]
        w.term.act("sonnet", "write_file", {"path": "other.md", "content": "v1"},
                   caused_by={"kind": "wake", "ref_id": "wake-sonnet"})
        theirs = w.sub.events_since()[-1]
        append = "import time; time.sleep(0.3); open('plan.md', 'a').write('+'); open('other.md', 'a').write('+')"
        for cause in (WAKE, {"kind": "wake", "ref_id": "wake-2"}):  # in the burst that wrote, then in a later one
            started = w.term.act("opus", "start_background", {"argv": py(append)}, caused_by=cause)
            w.term.join_background(started.data["proc_id"], timeout=20)
        exits = [ev for ev in w.sub.events_since() if ev.kind == "object.exogenous"]
        self.assertEqual(len(exits), 2)
        self.assertEqual([sorted(ev.payload["data"]["wrote"]) for ev in exits],
                         [sorted([w.uri("plan.md"), w.uri("other.md")])] * 2)
        # Opus's own process rewriting opus's file has not used it, in whichever burst.
        self.assertEqual(follow_ups(w.sub.events_since(), mine), ())
        # For sonnet's file the same exits are another party's doing.
        self.assertEqual(follow_ups(w.sub.events_since(), theirs), tuple(exits))
        # The two exits are opus's writes too, each in the burst that started the process.
        self.assertEqual([(x.event.action, x.writer, x.burst) for x in world_writes(w.sub.events_since())],
                         [("write_file", "opus", "wake-1"), ("write_file", "sonnet", "wake-sonnet"),
                          ("", "opus", "wake-1"), ("", "opus", "wake-2")])
        self.assertEqual(write_follow_up_counts(w.sub.events_since()), {"terminal": (4, 1)})
        # The exits are still the object changing on its own for the first reading.
        self.assertEqual(w.obf.to_dict()["objects"]["terminal"]["window_exo"][-2:],
                         [[f"proc:{PROGRAM}", "exit:0"]] * 2)

    def test_the_exits_of_two_background_processes_each_cite_their_own_start(self) -> None:
        w = self.world()
        starts = {}
        for actor, gate in (("opus", "go-a"), ("sonnet", "go-b")):
            started = w.term.act(actor, "start_background", {"argv": wait_for(gate)},
                                 caused_by={"kind": "wake", "ref_id": f"wake-{actor}"})
            starts[started.data["proc_id"]] = w.sub.events_since()[-1].event_id
        first, second = starts
        for gate, proc_id in (("go-b", second), ("go-a", first)):  # they end in the other order
            (w.sub.personal_root / gate).write_text("", encoding="utf-8")
            w.term.join_background(proc_id, timeout=20)
        exits = [ev for ev in w.sub.events_since() if ev.kind == "object.exogenous"]
        self.assertEqual([(ev.payload["proc_id"], ev.caused_by) for ev in exits],
                         [(p, {"kind": "event", "ref_id": starts[p]}) for p in (second, first)])

    def test_the_exit_of_a_process_whose_start_was_not_recorded_has_no_cause_and_no_known_doer(self) -> None:
        w = self.world()
        w.term.act("sonnet", "write_file", {"path": "log.txt", "content": "v1"}, caused_by=WAKE)
        (theirs,) = world_writes(w.sub.events_since())
        started = w.term.invoke("opus", "start_background", {"argv": py(  # past the substrate: nothing records it
            "open('log.txt', 'a').write('+')")})
        w.term.join_background(started.data["proc_id"], timeout=20)
        ended = w.sub.events_since()[-1]
        self.assertEqual((ended.kind, ended.caused_by), ("object.exogenous", None))
        self.assertEqual(ended.payload["data"]["wrote"], [w.uri("log.txt")])
        self.assertEqual(follow_ups(w.sub.events_since(), theirs.event), ())  # not an outside party's either
        self.assertEqual(len(world_writes(w.sub.events_since())), 1)
        # For the first reading it is still the object changing with nobody acting on it.
        self.assertEqual(w.obf.to_dict()["objects"]["terminal"]["window_exo"][-1], [f"proc:{PROGRAM}", "exit:0"])

    def test_files_a_background_process_leaves_on_exit_are_writes_of_its_starter_and_can_get_follow_ups(self) -> None:
        w = self.world()
        started = w.term.act("opus", "start_background", {"argv": py(
            "import time; time.sleep(0.3); open('result.csv', 'w').write('1,2')")}, caused_by=WAKE)
        w.term.join_background(started.data["proc_id"], timeout=20)
        (write,) = world_writes(w.sub.events_since())
        self.assertEqual((write.event.kind, write.event.actor_id, write.writer, write.burst, write.wrote),
                         ("object.exogenous", "", "opus", "wake-1", (w.uri("result.csv"),)))
        self.assertEqual(write_follow_up_counts(w.sub.events_since()), {"terminal": (1, 0)})
        w.term.act("opus", "read_file", {"path": "result.csv"}, caused_by=WAKE)  # the burst that started it
        w.term.act("opus", "read_file", {"path": "result.csv"}, caused_by={"kind": "wake", "ref_id": "wake-2"})
        self.assertEqual(write_follow_up_counts(w.sub.events_since()), {"terminal": (1, 0)})  # her own reads alone
        w.term.act("sonnet", "read_file", {"path": "result.csv"}, caused_by={"kind": "wake", "ref_id": "wake-s"})
        (write,) = world_writes(w.sub.events_since())
        self.assertEqual(write.first_follow_up, w.sub.events_since()[-1])
        self.assertEqual(write_follow_up_counts(w.sub.events_since()), {"terminal": (1, 1)})

    def start_partial(self, w: World, actor: str = "opus") -> str:
        """A process that has written `partial.log` and goes on running."""
        started = w.term.act(actor, "start_background", {"argv": py(
            "import time; open('partial.log', 'w').write('x'); time.sleep(60)")}, caused_by=WAKE)
        self.assertNotIn("wrote", started.data)
        deadline = time.monotonic() + 20
        while not (w.sub.personal_root / "partial.log").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return started.data["proc_id"]

    def test_what_a_stopped_process_left_belongs_to_its_starter_in_the_burst_of_the_start(self) -> None:
        for stopper, wake in (("opus", "wake-1"), ("opus", "wake-2"), ("sonnet", "wake-s")):
            with self.subTest(stopper=stopper, wake=wake):
                w = self.world()
                proc_id = self.start_partial(w)
                start = w.sub.events_since()[-1]
                stopped = w.term.act(stopper, "stop_background", {"proc_id": proc_id},
                                     caused_by={"kind": "wake", "ref_id": wake})
                self.assertTrue(stopped.ok, stopped.error)
                self.assertNotIn("wrote", stopped.data)
                ended, stop = w.sub.events_since()[-2:]  # already recorded when the stop returns
                self.assertEqual((stop.action, stop.uris, stop.target_ids), ("stop_background", (), ()))
                self.assertEqual((ended.actor_id, ended.action, ended.caused_by),
                                 ("", "", {"kind": "event", "ref_id": start.event_id}))
                (write,) = world_writes(w.sub.events_since())
                self.assertEqual((write.event, write.writer, write.burst, write.wrote),
                                 (ended, "opus", "wake-1", (w.uri("partial.log"),)))
                w.term.act("opus", "read_file", {"path": "partial.log"}, caused_by=WAKE)  # the starter, same burst
                self.assertEqual(follow_ups(w.sub.events_since(), ended), ())
                w.term.act("sonnet", "read_file", {"path": "partial.log"}, caused_by={"kind": "wake", "ref_id": "w-9"})
                self.assertEqual(follow_ups(w.sub.events_since(), ended), (w.sub.events_since()[-1],))
                w.term.join_background(proc_id, timeout=20)
                self.assertEqual(sum(e.payload.get("proc_id") == proc_id for e in w.sub.events_since()), 1)  # once
                # For the first reading nothing changed by itself: the stop is an action with an outcome.
                self.assertEqual(w.obf.to_dict()["objects"]["terminal"]["window_exo"], [["", "registered"]])

    def test_a_process_stopped_on_request_has_not_failed(self) -> None:
        w = self.world()
        w.term.act("sonnet", "write_file", {"path": "partial.log", "content": "v1"}, caused_by=WAKE)
        theirs = w.sub.events_since()[-1]
        started = w.term.act("opus", "start_background", {"argv": py(
            "import time; open('partial.log', 'a').write('+'); open('ready', 'w').close(); time.sleep(60)")}, caused_by=WAKE)
        deadline = time.monotonic() + 20
        while not (w.sub.personal_root / "ready").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        w.term.act("opus", "stop_background", {"proc_id": started.data["proc_id"]}, caused_by=WAKE)
        ended = w.sub.events_since()[-2]
        self.assertEqual(ended.kind, "object.stopped")
        self.assertNotEqual(ended.payload["exit_code"], 0)
        self.assertIsNot(ended.payload["ok"], False)
        self.assertEqual(follow_ups(w.sub.events_since(), theirs), (ended,))

    def test_what_a_process_left_is_recorded_when_the_terminal_closes(self) -> None:
        w = self.world()
        self.start_partial(w)
        w.term.close()
        (write,) = world_writes(w.sub.events_since())
        self.assertEqual((write.writer, write.wrote), ("opus", (w.uri("partial.log"),)))

    def test_a_process_that_ends_with_an_error_is_a_failed_action_whose_files_are_still_a_write(self) -> None:
        for code, ok in ((0, True), (3, False)):
            with self.subTest(code=code):
                w = self.world()
                w.term.act("sonnet", "write_file", {"path": "log.txt", "content": "v1"}, caused_by=WAKE)
                theirs = w.sub.events_since()[-1]
                started = w.term.act("opus", "start_background", {"argv": py(
                    f"open('log.txt', 'a').write('+'); raise SystemExit({code})")}, caused_by=WAKE)
                w.term.join_background(started.data["proc_id"], timeout=20)
                ended = w.sub.events_since()[-1]
                self.assertIs(ended.payload["ok"], ok)
                self.assertEqual(follow_ups(w.sub.events_since(), theirs), (ended,) if ok else ())
                self.assertEqual(world_writes(w.sub.events_since())[-1].event, ended)

    def test_polling_a_finished_process_does_not_declare_its_files_again(self) -> None:
        w = self.world()
        started = w.term.act("opus", "start_background", {"argv": py("open('out.txt', 'w').write('x')")}, caused_by=WAKE)
        w.term.join_background(started.data["proc_id"], timeout=20)
        polled = w.term.act("opus", "poll_background", {"proc_id": started.data["proc_id"]}, caused_by=WAKE)
        self.assertEqual(polled.data["status"], "exited")
        self.assertNotIn("wrote", polled.data)
        self.assertEqual(len(world_writes(w.sub.events_since())), 1)

    def test_an_exit_is_not_reported_before_its_start_is_recorded(self) -> None:
        w = self.world()
        start = w.term._do_start_background

        def slow_start(*args):  # the process is over before the invocation that started it is recorded
            receipt = start(*args)
            deadline = time.monotonic() + 20
            while (w.term.view("opus")["background"][receipt.data["proc_id"]]["status"] == "running"
                   and time.monotonic() < deadline):
                time.sleep(0.02)
            time.sleep(0.2)
            return receipt

        w.term._do_start_background = slow_start
        started = w.term.act("opus", "start_background", {"argv": py("pass")}, caused_by=WAKE)
        w.term.join_background(started.data["proc_id"], timeout=20)
        begun, ended = w.sub.events_since()[-2:]
        self.assertEqual((begun.action, ended.kind), ("start_background", "object.exogenous"))
        self.assertEqual(ended.caused_by, {"kind": "event", "ref_id": begun.event_id})

    def test_the_start_recorded_for_another_terminal_is_never_the_cause_of_an_exit(self) -> None:
        w = self.world()
        second = TerminalWorldObject(w.sub, object_id="terminal-2", clock=w.clock)
        w.sub.register_object(second)
        self.addCleanup(second.close)
        mine = w.term.invoke("opus", "start_background", {"argv": wait_for("go")}).data["proc_id"]  # not recorded
        theirs = second.act("sonnet", "start_background", {"argv": wait_for("go")}, caused_by=WAKE).data["proc_id"]
        self.assertEqual(mine, theirs)  # each terminal numbers its own
        (w.sub.personal_root / "go").write_text("", encoding="utf-8")
        w.term.join_background(mine, timeout=20)
        second.join_background(theirs, timeout=20)
        causes = {e.source_id: e.caused_by for e in w.sub.events_since() if e.kind == "object.exogenous"}
        self.assertIsNone(causes["terminal"])
        self.assertIsNotNone(causes["terminal-2"])

    def test_an_agent_stop_is_its_own_action_not_an_exogenous_exit(self) -> None:
        w = self.world()
        started = w.term.act("opus", "start_background", {"argv": py("import time; time.sleep(60)")}, caused_by=WAKE)
        proc_id = started.data["proc_id"]
        stopped = w.term.act("opus", "stop_background", {"proc_id": proc_id}, caused_by=WAKE)
        self.assertTrue(stopped.ok, stopped.error)
        self.assertEqual(stopped.data["status"], "stopped")
        self.assertIsNotNone(stopped.data["exit_code"])
        w.term.join_background(proc_id, timeout=20)  # the waiter has finished: nothing more can arrive
        self.assertEqual([e["kind"] for e in w.disk_events() if e["kind"] == "object.exogenous"], [])
        again = w.term.act("opus", "stop_background", {"proc_id": proc_id}, caused_by=WAKE)
        self.assertFalse(again.ok)

    def test_state_survives_a_restart_and_running_processes_become_lost(self) -> None:
        w = self.world()
        done = w.term.act("opus", "start_background", {"argv": py("raise SystemExit(0)")}, caused_by=WAKE).data["proc_id"]
        w.term.join_background(done, timeout=20)
        running = w.term.act("opus", "start_background", {"argv": py("import time; time.sleep(60)")},
                             caused_by=WAKE).data["proc_id"]
        w.term.act("opus", "run_command", {"argv": py("1")}, caused_by=WAKE)
        reborn = w.make_terminal()
        view = reborn.view("opus")
        self.assertEqual(view["commands_run"], 1)
        self.assertEqual((view["background"][done]["status"], view["background"][done]["exit_code"]), ("exited", 0))
        self.assertEqual(view["background"][running]["status"], "lost")
        self.assertEqual(reborn.invoke("opus", "start_background", {"argv": py("1")}).data["proc_id"], "proc-3")
        reborn.close()


class OnlyPossibleWriterTests(Base):
    """A changed file is declared only when the action was the only one that could have written it."""

    def start(self, w: World, argv: list[str], actor: str = "opus") -> str:
        return w.term.act(actor, "start_background", {"argv": argv}, caused_by=WAKE).data["proc_id"]

    def end(self, w: World, gate: str, proc_id: str) -> dict:
        """Let a process waiting for `gate` end, and return what its exit declared.

        The test itself makes the gate file, which no record tells the Terminal, so it is left out.
        """
        (w.sub.personal_root / gate).write_text("", encoding="utf-8")
        w.term.join_background(proc_id, timeout=20)
        ended = w.sub.events_since()[-1]
        self.assertEqual((ended.kind, ended.payload["proc_id"]), ("object.exogenous", proc_id))
        about = {*ended.target_ids, *ended.uris, *ended.payload["data"].get("wrote", ())}
        return {"wrote": sorted(about - {w.uri(gate)}), "diff": ended.payload["file_diff"]}

    def test_a_process_that_only_waits_does_not_declare_a_file_written_meanwhile_by_write_file(self) -> None:
        w = self.world()
        proc = self.start(w, wait_for("go"))
        note = w.term.act("sonnet", "write_file", {"path": "note.md", "content": "v1"}, caused_by=WAKE)
        self.assertEqual(note.data["wrote"], [w.uri("note.md")])
        ended = self.end(w, "go", proc)
        self.assertEqual(ended["wrote"], [])
        self.assertIn(w.uri("note.md"), ended["diff"]["created"])  # seen, and not attributed
        # The one file is one write, its writer's, and the exit did not follow it up.
        write = next(x for x in world_writes(w.sub.events_since()) if w.uri("note.md") in x.wrote)
        self.assertEqual((write.writer, write.first_follow_up), ("sonnet", None))
        self.assertEqual(sum(w.uri("note.md") in x.wrote for x in world_writes(w.sub.events_since())), 1)

    def test_a_process_does_not_declare_a_file_write_file_rewrote_with_the_same_content(self) -> None:
        w = self.world()
        note = {"path": "note.md", "content": "v1"}
        w.term.act("sonnet", "write_file", note, caused_by=WAKE)
        proc = self.start(w, wait_for("go"))
        w.term.act("sonnet", "write_file", note, caused_by=WAKE)
        self.assertEqual(self.end(w, "go", proc)["wrote"], [])

    def test_a_process_still_declares_its_own_file_beside_one_written_by_write_file(self) -> None:
        w = self.world()
        proc = self.start(w, wait_for("go", "open('mine.txt', 'w').write('x')"))
        w.term.act("sonnet", "write_file", {"path": "note.md", "content": "v1"}, caused_by=WAKE)
        self.assertEqual(self.end(w, "go", proc)["wrote"], [w.uri("mine.txt")])

    def test_a_command_does_not_declare_a_file_a_background_process_wrote_meanwhile(self) -> None:
        w = self.world()
        proc = self.start(w, wait_for("go", "open('theirs.txt', 'w').write('x')", "then"))
        ran = w.term.act("sonnet", "run_command", {"argv": py(  # makes the process write, and waits until it has
            "import os, time; open('go', 'w').close()\nwhile not os.path.exists('theirs.txt'): time.sleep(0.02)")},
            caused_by=WAKE)
        self.assertTrue(ran.ok, ran.error)
        self.assertIn(w.uri("theirs.txt"), ran.data["file_diff"]["created"])
        self.assertNotIn("wrote", ran.data)
        self.assertEqual(w.sub.events_since()[-1].uris, ())
        # Nor can the process's own exit say which of the files were its own.
        self.assertEqual(self.end(w, "then", proc)["wrote"], [])
        self.assertEqual(world_writes(w.sub.events_since()), [])

    def test_two_processes_running_side_by_side_declare_nothing(self) -> None:
        w = self.world()
        one = self.start(w, wait_for("go-1", "open('one.txt', 'w').write('x')"))
        two = self.start(w, wait_for("go-2", "open('two.txt', 'w').write('x')"))
        self.assertEqual(self.end(w, "go-1", one)["wrote"], [])
        self.assertEqual(self.end(w, "go-2", two)["wrote"], [])  # it ran alone at the end, not all along
        self.assertEqual(world_writes(w.sub.events_since()), [])
        alone = w.term.act("opus", "run_command", {"argv": py("open('three.txt', 'w').write('x')")}, caused_by=WAKE)
        self.assertEqual(alone.data["wrote"], [w.uri("three.txt")])  # and afterwards nothing is ambiguous

    def test_another_terminal_of_the_same_substrate_is_another_possible_writer(self) -> None:
        w = self.world()
        second = TerminalWorldObject(w.sub, object_id="terminal-2", clock=w.clock)
        w.sub.register_object(second)
        self.addCleanup(second.close)
        proc = self.start(w, wait_for("go"))
        ran = second.act("sonnet", "run_command", {"argv": py("open('b.txt', 'w').write('x')")}, caused_by=WAKE)
        self.assertNotIn("wrote", ran.data)
        second.act("sonnet", "write_file", {"path": "c.txt", "content": "x"}, caused_by=WAKE)
        self.assertEqual(self.end(w, "go", proc)["wrote"], [])

    def test_a_command_that_could_not_start_is_not_a_writer_afterwards(self) -> None:
        w = self.world()
        for action in ("run_command", "start_background"):
            with self.assertRaises(OSError):
                w.term.act("opus", action, {"argv": ["no-such-program-anywhere"]}, caused_by=WAKE)
        ran = w.term.act("opus", "run_command", {"argv": py("open('a.txt', 'w').write('x')")}, caused_by=WAKE)
        self.assertEqual(ran.data["wrote"], [w.uri("a.txt")])

    def test_what_the_system_keeps_for_itself_is_never_reported(self) -> None:
        for layout in ("records in the root itself", "records in a folder of the root", "a kernel kept elsewhere"):
            with self.subTest(layout=layout):
                root = self.root / layout.replace(" ", "-")
                home, clock = root / "me", Clock()
                kernel = None
                if layout == "a kernel kept elsewhere":
                    kernel = WorldKernel(state_path=home / "deep" / "kernel.json", clock=clock)
                records = home / "records" if layout == "records in a folder of the root" else home
                sub = SharedSubstrate(home, persist_dir=records, kernel=kernel, clock=clock)
                term = TerminalWorldObject(sub, state_path=home / "work" / "terminal.json", clock=clock)
                sub.register_object(term)
                self.addCleanup(term.close)
                made = sub.resolve_uri("made.txt").as_uri()
                # Everything is recorded and saved while the process runs, by its start and by the listing.
                started = term.act("opus", "start_background", {"argv": wait_for(
                    "go", "open('made.txt', 'w').write('x')")}, caused_by=WAKE)
                term.act("opus", "list_files", {}, caused_by=WAKE)
                for kept in (sub.events_log_path, sub.kernel.state_path, sub.kernel.trajectory_path,
                             sub.open_objects.state_path, home / "work" / "terminal.json"):
                    if not kept.exists():  # the registry, not saved by anything here
                        kept.write_text("{}", encoding="utf-8")
                    for beside in (f"{kept.name}.lock", f".{kept.name}.lock", f".{kept.name}.k3x9.tmp"):
                        kept.with_name(beside).touch()  # as a lock or a save under way leaves them
                term.act("opus", "write_file", {"path": "go", "content": ""}, caused_by=WAKE)
                term.join_background(started.data["proc_id"], timeout=20)
                ended = sub.events_since()[-1]
                self.assertEqual(ended.payload["data"]["wrote"], [made])
                self.assertEqual(ended.payload["file_diff"],
                                 {"created": sorted([made, sub.resolve_uri("go").as_uri()]), "modified": [], "deleted": []})
                ran = term.act("opus", "run_command", {"argv": py("open('b.txt', 'w').write('x')")}, caused_by=WAKE)
                self.assertEqual(ran.data["wrote"], [sub.resolve_uri("b.txt").as_uri()])


class KernelSeamTests(Base):
    def test_idle_terminal_has_zero_exogenous_entropy(self) -> None:
        w = self.world()
        for i in range(5):
            w.term.act("opus", "run_command", {"argv": py(f"print({i})")}, caused_by=WAKE)
        w.term.act("opus", "write_file", {"path": "a.txt", "content": "a"}, caused_by=WAKE)
        state = w.obf.to_dict()["objects"]["terminal"]
        self.assertEqual(state["window_exo"], [["", "registered"]])  # only the substrate's registration event
        self.assertEqual(len(state["window_actions"]), 6)
        w.obf.update_calibration("terminal")
        self.assertEqual(w.obf.vector("terminal")["h_exo"], 0.0)
        self.assertEqual(w.obf.vector("terminal")["kappa_write"], 1.0)

    def test_action_key_is_the_whole_command(self) -> None:
        w = self.world()
        keys = [w.term.act("opus", "run_command", {"argv": py(code)}, caused_by=WAKE).data["action_key"]
                for code in ("print(1)", "print(2)", "print(1)")]
        self.assertEqual(keys[0], keys[2])  # the same choice
        self.assertNotEqual(keys[0], keys[1])  # a different command is a different choice
        self.assertTrue(all(k.startswith(f"run_command:{PROGRAM}:") for k in keys))

    def test_background_exits_feed_the_exogenous_track(self) -> None:
        w = self.world()
        for code in (0, 1, 2, 0):
            pid = w.term.act("opus", "start_background", {"argv": py(f"raise SystemExit({code})")},
                             caused_by=WAKE).data["proc_id"]
            w.term.join_background(pid, timeout=20)
        exo = w.obf.to_dict()["objects"]["terminal"]["window_exo"]
        self.assertEqual(exo[1:], [[f"proc:{PROGRAM}", f"exit:{c}"] for c in (0, 1, 2, 0)])

    def test_a_reference_bridges_24_hours_from_a_page_to_an_artifact(self) -> None:
        w = self.world()
        w.sub.emit_event(__import__("harness_agent.places.world_substrate", fromlist=["WorldEvent"]).WorldEvent(
            seq=0, ts=T0, kind="object.invoked", actor_id="opus", source_id="browser", action="self_browse",
            target_ids=("https://example.org/paper",), uris=("https://example.org/paper",), outcome_key="page:1",
            caused_by=WAKE))
        w.clock.t = T0 + 20 * 3600
        w.term.act("opus", "write_file", {"path": "repro.py", "content": "print(1)\n",
                                          "target_ids": ["https://example.org/paper"]}, caused_by=WAKE)
        weights = w.etg.channel_weights("terminal", "https://example.org/paper", t=w.clock.t)
        self.assertGreater(weights["ref"], 0.0)
        self.assertIn(w.uri("repro.py"), w.etg.nodes())

    def test_kernel_gate_forbids_importing_the_terminal_object(self) -> None:
        from test_v2_kernel_dag_gate import import_violations
        for module in ("objective_broadcast", "event_topology", "world_substrate"):
            problems, _ = import_violations("from harness_agent.places import terminal_object\n",
                                            f"harness_agent.places.{module}")
            self.assertTrue(problems, module)


class WhoCanSeeTests(Base):
    def test_what_one_agent_does_here_is_visible_to_it_alone(self) -> None:
        w = self.world()
        w.term.act("opus", "run_command", {"argv": py("print('opus-only')")}, caused_by=WAKE)
        w.term.act("opus", "read_file", {"path": "nowhere.txt"}, caused_by=WAKE)  # a refused request is a record too
        ended = w.term.act("opus", "start_background", {"argv": py("open('out.txt', 'w').write('x')")}, caused_by=WAKE)
        w.term.join_background(ended.data["proc_id"], timeout=20)
        stopped = w.term.act("opus", "start_background", {"argv": py("import time; time.sleep(60)")}, caused_by=WAKE)
        w.term.act("sonnet", "stop_background", {"proc_id": stopped.data["proc_id"]},
                   caused_by={"kind": "wake", "ref_id": "wake-s"})
        w.term.join_background(stopped.data["proc_id"], timeout=20)
        seen = [(ev.kind, ev.action, ev.vis) for ev in w.sub.events_since() if ev.kind != "object.registered"]
        self.assertCountEqual(seen, [
            ("object.invoked", "run_command", ("opus",)), ("object.invoked", "read_file", ("opus",)),
            ("object.invoked", "start_background", ("opus",)), ("object.exogenous", "", ("opus",)),
            ("object.invoked", "start_background", ("opus",)), ("object.stopped", "", ("opus",)),
            ("object.invoked", "stop_background", ("sonnet",)),
        ])
        self.assertEqual({ev.action for ev in w.sub.events_since(actor_id="sonnet")}, {"", "stop_background"})
        mine = w.term.view("opus")["background"]
        self.assertEqual({pid: p["vis"] for pid, p in mine.items()},
                         {ended.data["proc_id"]: ["opus"], stopped.data["proc_id"]: ["opus"]})
        self.assertEqual((w.term.view("sonnet")["background"], w.term.view("")["background"]), ({}, {}))
        self.assertEqual(w.make_terminal().view("opus")["background"].keys(), mine.keys())


class DeclaredActionTests(Base):
    def test_every_action_is_declared_and_every_declaration_is_accepted(self) -> None:
        w = self.world()
        self.assertIsInstance(w.term, DeclaresActions)
        parameters = check_form(self, w.term.declared_actions("opus"))
        self.assertEqual(set(parameters), {n.removeprefix("_do_") for n in dir(TerminalWorldObject) if n.startswith("_do_")})
        self.assertEqual(len(parameters), w.term.spec().declared_action_count)
        w.write("a.txt", "a")
        calls = [
            ("run_command", {"command": "echo hi", "cwd": ".", "timeout_s": 60}), ("run_command", {"argv": py("pass")}),
            ("start_background", {"command": "echo hi", "cwd": ".", "target_ids": ["thought-1"]}),
            ("start_background", {"argv": py("import time; time.sleep(60)")}),
            ("poll_background", {"proc_id": "proc-1"}), ("stop_background", {"proc_id": "proc-2"}),
            ("write_file", {"path": "b.txt", "content": "b", "cwd": "."}), ("read_file", {"path": "a.txt", "cwd": "."}),
            ("list_files", {}), ("list_files", {"path": "."}),
        ]
        check_calls(self, parameters, calls)
        for action, args in calls:
            with self.subTest(action=action, args=args):
                receipt = w.term.act("opus", action, args, caused_by=WAKE)
                self.assertTrue(receipt.ok, receipt.error)
        self.assertFalse(w.term.act("opus", "fly", {}, caused_by=WAKE).ok)
        w.term.declared_actions("opus")[0]["parameters"].clear()  # a copy: the declaration itself stays
        self.assertEqual(check_form(self, w.term.declared_actions("opus")), parameters)


if __name__ == "__main__":
    unittest.main()
