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
from harness_agent.places.event_topology import EventTopologyGraph
from harness_agent.places.objective_broadcast import ObjectiveBroadcastField
from harness_agent.places.terminal_object import TerminalWorldObject
from harness_agent.places.world_substrate import (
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

    def uri(self, rel: str) -> str:
        return self.sub.resolve_uri(self.sub.personal_root / rel).as_uri()

    def disk_events(self) -> list[dict]:
        lines = (self.root / "state" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]


def py(code: str) -> list[str]:
    return [PY, "-c", code]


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

    def test_a_command_declares_files_it_wrote_under_another_authorized_root(self) -> None:
        mounted = self.root / "workspace"
        mounted.mkdir()
        w = self.world(mounted=(mounted,))
        target = mounted / "report.txt"
        receipt = w.term.act("opus", "run_command", {"argv": py(
            f"open({str(target)!r}, 'w').write('x'); open('here.txt', 'w').write('y')")}, caused_by=WAKE)
        self.assertTrue(receipt.ok, receipt.error)
        there = w.sub.resolve_uri(target).as_uri()
        self.assertEqual(receipt.data["cwd"], w.sub.personal_root.as_uri())
        self.assertEqual(sorted(receipt.data["wrote"]), sorted([w.uri("here.txt"), there]))
        self.assertEqual(sorted(receipt.data["file_diff"]["created"]), sorted([w.uri("here.txt"), there]))
        self.assertIn(there, w.disk_events()[-1]["uris"])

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
        self.assertEqual(w.term.view("")["background"], {})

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
        # Still on the exogenous track, and citing the record of its start: the records say whose it was.
        self.assertEqual(ev["caused_by"], {"kind": "exogenous", "ref_id": start_ev.event_id})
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

    def test_stopping_a_background_process_declares_the_files_it_left_and_starting_one_declares_none(self) -> None:
        w = self.world()
        started = w.term.act("opus", "start_background", {"argv": py(
            "import time; open('partial.log', 'w').write('x'); time.sleep(60)")}, caused_by=WAKE)
        self.assertNotIn("wrote", started.data)
        deadline = time.monotonic() + 20
        while not (w.sub.personal_root / "partial.log").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        stopped = w.term.act("opus", "stop_background", {"proc_id": started.data["proc_id"]}, caused_by=WAKE)
        self.assertTrue(stopped.ok, stopped.error)
        self.assertEqual(stopped.data["wrote"], [w.uri("partial.log")])
        self.assertEqual([x.event.action for x in world_writes(w.sub.events_since())], ["stop_background"])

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
        view = reborn.view("")
        self.assertEqual(view["commands_run"], 1)
        self.assertEqual((view["background"][done]["status"], view["background"][done]["exit_code"]), ("exited", 0))
        self.assertEqual(view["background"][running]["status"], "lost")
        self.assertEqual(reborn.invoke("opus", "start_background", {"argv": py("1")}).data["proc_id"], "proc-3")
        reborn.close()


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


if __name__ == "__main__":
    unittest.main()
