"""Regression tests for Windows tempfile permission storms, O(1) Trace append,
and idle tick disk-read caching."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness.core.episodes import Follow, read_records
from harness.core.trace import Trace
from test_units import Episode, program


class KernelTempPermissionStormTests(unittest.TestCase):
    def test_told_large_output_under_host_approval_never_triggers_temp_permission_storm(self):
        """Under resident host_approval (check_local_writes=True), saving >30k output in kernel.told()
        must not trigger permission denials or Windows mkdtemp 10,000x retries."""
        calls: list[dict] = []

        def approval_handler(req: dict):
            calls.append(dict(req))
            # Cap retries so the fail-before test finishes fast instead of burning 10k IPCs.
            if len(calls) >= 20:
                return True, ""
            return False, "unconnected directory defaults to learn (read-only)"

        with Episode([program("print('A' * 35000)"), "<finish>done</finish>"]) as episode:
            episode.run.approval_handler = approval_handler
            summary = episode.end()
            cell = episode.records("cell")[0]["result"]
            perms = episode.records("program_permission")
        self.assertEqual(summary["status"], "finished")
        self.assertEqual(calls, [], f"kernel.told() must not ask host approval, got {len(calls)} asks")
        self.assertEqual(perms, [])
        self.assertIn("Full output saved to:", cell.get("stdout", ""))
        self.assertIn("Preview (first", cell.get("stdout", ""))

    def test_user_tempfile_mkdtemp_and_mkstemp_denied_once_not_10000_times(self):
        """User code calling tempfile.mkdtemp/mkstemp in a denied folder must fail on attempt #1
        with a single permission check instead of looping TMP_MAX (10,000) times on Windows."""
        calls: list[dict] = []

        def approval_handler(req: dict):
            calls.append(dict(req))
            if len(calls) >= 20:
                return True, ""
            return False, "unconnected directory defaults to learn (read-only)"

        with TemporaryDirectory(dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) as elsewhere:
            body = "\n".join([
                "import tempfile",
                f"there = {elsewhere!r}",
                "for label, fn in [('mkdtemp', lambda: tempfile.mkdtemp(dir=there)),",
                "                  ('mkstemp', lambda: tempfile.mkstemp(dir=there))]:",
                "    try:",
                "        fn()",
                "        print(label, 'UNEXPECTED_OK')",
                "    except PermissionError as err:",
                "        print(label, 'REFUSED', 'read-only' in str(err))",
            ])
            with Episode([program(body), "<finish>done</finish>"]) as episode:
                episode.run.approval_handler = approval_handler
                summary = episode.end()
                out = (episode.records("cell")[0]["result"].get("stdout") or "").strip().splitlines()
                perms = episode.records("program_permission")
        self.assertEqual(summary["status"], "finished")
        self.assertEqual(out, ["mkdtemp REFUSED True", "mkstemp REFUSED True"])
        self.assertEqual(len(calls), 2, f"expected 1 ask per tempfile call, got {len(calls)}")
        self.assertEqual([(p["action"], p["allowed"]) for p in perms], [("write", False), ("write", False)])

    def test_user_tempfile_mkdtemp_and_mkstemp_allowed_once_without_double_asking(self):
        """When host approves a tempfile.mkdtemp/mkstemp once, the subsequent os.mkdir/os.open
        for that exact path must not trigger a duplicate approval ask."""
        calls: list[dict] = []

        def approval_handler(req: dict):
            calls.append(dict(req))
            return True, ""

        with TemporaryDirectory(dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) as elsewhere:
            body = "\n".join([
                "import os, tempfile",
                f"there = {elsewhere!r}",
                "d = tempfile.mkdtemp(dir=there)",
                "fd, f = tempfile.mkstemp(dir=there)",
                "os.close(fd)",
                "print('OK', os.path.isdir(d), os.path.isfile(f))",
            ])
            with Episode([program(body), "<finish>done</finish>"]) as episode:
                episode.run.approval_handler = approval_handler
                summary = episode.end()
                out = (episode.records("cell")[0]["result"].get("stdout") or "").strip()
        self.assertEqual(summary["status"], "finished")
        self.assertEqual(out, "OK True True")
        self.assertEqual(len(calls), 2, f"expected 1 ask each for mkdtemp & mkstemp, got {len(calls)}: {calls}")


class TraceAppendTailReadTests(unittest.TestCase):
    def test_trace_append_reads_only_tail_not_full_history(self):
        """Trace(dir, append=True) must resolve sequence in O(1) from the file tail instead of
        calling json.loads() on every historical record."""
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "events.jsonl"
            lines = [json.dumps({"seq": i, "time": 1000.0 + i, "event": "state", "status": "IDLE"}) for i in range(5000)]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            real_loads = json.loads
            load_count = 0

            def counting_loads(*args, **kwargs):
                nonlocal load_count
                load_count += 1
                return real_loads(*args, **kwargs)

            with mock.patch("harness.core.trace.json.loads", side_effect=counting_loads):
                trace = Trace(directory, append=True)
            self.assertEqual(trace.sequence, 5000)
            self.assertLessEqual(load_count, 2, f"Trace(append=True) parsed {load_count} lines instead of O(1) tail")
            rec = trace.emit("state", status="RUNNING")
            self.assertEqual(rec["seq"], 5000)

    def test_trace_append_handles_very_long_last_line(self):
        """Tail reader must expand chunk size when the final JSON record exceeds 64 KB."""
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "events.jsonl"
            big = "x" * 100_000
            content = (
                json.dumps({"seq": 0, "event": "state", "status": "RUNNING"}) + "\n"
                + json.dumps({"seq": 1, "event": "model_reply", "text": big}) + "\n"
            )
            path.write_text(content, encoding="utf-8")
            trace = Trace(directory, append=True)
            self.assertEqual(trace.sequence, 2)
            rec = trace.emit("state", status="FINISHED")
            self.assertEqual(rec["seq"], 2)
            self.assertEqual(len(read_records(directory)), 3)

    def test_trace_append_truncates_interrupted_tail_after_validating_previous_line(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "events.jsonl"
            prefix = (
                json.dumps({"seq": 0, "event": "state", "status": "RUNNING"}) + "\n"
                + json.dumps({"seq": 1, "event": "state", "status": "IDLE"}) + "\n"
            ).encode("utf-8")
            path.write_bytes(prefix + b'{"seq":2,"event":"partial')
            trace = Trace(directory, append=True)
            self.assertEqual(trace.sequence, 2)
            rec = trace.emit("state", status="FINISHED")
            self.assertEqual(rec["seq"], 2)
            rows = Follow(directory).next()
            self.assertEqual([r["seq"] for r in rows], [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
