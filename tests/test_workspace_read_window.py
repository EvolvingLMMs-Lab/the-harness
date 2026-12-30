"""Contract tests for enlarged read_file/read_output windows and 1-based line-range slicing."""
from __future__ import annotations

import ast
import inspect
import os
from pathlib import Path
import tempfile
import unittest

import helpers  # noqa: F401
from harness.core import ssh as core_ssh
from harness.runtime.events import sanitize_skill_args, summarize_skill_result
from harness.tui.agent import _skill_label
from harness_workspace.session import WorkspaceSkills
from harness_workspace.worker import (
    DEFAULT_OUTPUT_LIMIT,
    DEFAULT_READ_LIMIT,
    MAX_READ_LIMIT,
    WorkspaceEnvironment,
    digest,
    window,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_remote_window():
    """Compile and extract _window from the embedded SSH remote agent script without spawning ssh."""
    tree = ast.parse(core_ssh._REMOTE_AGENT_SCRIPT, filename="<remote-agent>")
    wanted_assigns = {"_DEFAULT_READ_LIMIT", "_DEFAULT_OUTPUT_LIMIT", "_MAX_READ_LIMIT", "_LINE_COUNT_MAX_BYTES"}
    wanted_funcs = {"_count_newlines", "_trim_utf8", "_window"}
    selected = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = {t.id for t in node.targets if isinstance(t, ast.Name)}
            if targets & wanted_assigns:
                selected.append(node)
        elif isinstance(node, ast.FunctionDef) and node.name in wanted_funcs:
            selected.append(node)
    mod = ast.Module(body=selected, type_ignores=[])
    ns = {"os": os}
    exec(compile(mod, "<remote-agent-window>", "exec"), ns)
    return ns["_window"]


class WorkspaceReadWindowTests(unittest.TestCase):
    def test_default_48kb_window_and_limit_bounds(self):
        self.assertEqual(DEFAULT_READ_LIMIT, 48000)
        self.assertEqual(DEFAULT_OUTPUT_LIMIT, 32000)
        self.assertEqual(MAX_READ_LIMIT, 64000)
        self.assertEqual(inspect.signature(WorkspaceSkills.read_file).parameters["limit"].default, 48000)
        self.assertEqual(inspect.signature(WorkspaceSkills.read_output).parameters["limit"].default, 32000)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # ~40KB UTF-8 file containing ASCII + CJK text
            lines = [f"line {i:04d}: 配置与测试 payload {'x' * 28}\n" for i in range(1, 701)]
            content = "".join(lines)
            self.assertGreater(len(content.encode("utf-8")), 38000)
            self.assertLess(len(content.encode("utf-8")), DEFAULT_READ_LIMIT)
            target = root / "medium.txt"
            target.write_text(content, encoding="utf-8", newline="\n")

            res = window(target, include_lines=True)
            self.assertFalse(res["truncated"])
            self.assertEqual(res["text"], content)
            self.assertEqual(res["offset"], 0)
            self.assertEqual(res["next_offset"], res["bytes"])
            self.assertEqual(res["start_line"], 1)
            self.assertEqual(res["end_line"], 700)
            self.assertEqual(res["total_lines"], 700)

            for bad_kwargs in (
                {"limit": MAX_READ_LIMIT + 1},
                {"limit": 0},
                {"limit": True},
                {"offset": -1},
                {"offset": False},
            ):
                with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_kwargs}"):
                    window(target, **bad_kwargs)

            with tempfile.TemporaryDirectory() as art_tmp:
                worker = WorkspaceEnvironment(folder=root, artifacts=Path(art_tmp))
                try:
                    read_res = worker._operate({"type": "read", "path": "medium.txt"}, {})
                    self.assertFalse(read_res["truncated"])
                    self.assertEqual(read_res["sha256"], digest(target))
                    self.assertEqual(read_res["start_line"], 1)
                    self.assertEqual(read_res["end_line"], 700)
                    write_res = worker._operate(
                        {"type": "write", "path": "medium.txt", "text": content + "appended\n",
                         "expected": read_res["sha256"]},
                        {},
                    )
                    self.assertNotIn("conflict", write_res)
                    self.assertEqual(write_res["lines"], 701)
                finally:
                    worker.close()

    def test_line_range_slicing_boundaries_and_utf8_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lines = [f"L{i:04d} 中文内容 {'a' * 42}\n" for i in range(1, 1501)]
            full_text = "".join(lines)
            big = root / "big.txt"
            big.write_text(full_text, encoding="utf-8", newline="\n")

            # Exact middle slice
            mid = window(big, start_line=1200, end_line=1250, include_lines=True)
            expected_mid = "".join(lines[1199:1250])
            self.assertEqual(mid["text"], expected_mid)
            self.assertFalse(mid["truncated"])
            self.assertEqual(mid["start_line"], 1200)
            self.assertEqual(mid["end_line"], 1250)
            self.assertEqual(mid["total_lines"], 1500)
            expected_off = len("".join(lines[:1199]).encode("utf-8"))
            self.assertEqual(mid["offset"], expected_off)
            self.assertEqual(mid["next_offset"], expected_off + len(expected_mid.encode("utf-8")))

            # start_line only (through EOF)
            tail = window(big, start_line=1490, include_lines=True)
            self.assertEqual(tail["text"], "".join(lines[1489:]))
            self.assertFalse(tail["truncated"])
            self.assertEqual(tail["start_line"], 1490)
            self.assertEqual(tail["end_line"], 1500)
            self.assertEqual(tail["total_lines"], 1500)

            # end_line only (starts at line 1)
            head = window(big, end_line=5, include_lines=True)
            self.assertEqual(head["text"], "".join(lines[:5]))
            self.assertFalse(head["truncated"])
            self.assertEqual(head["start_line"], 1)
            self.assertEqual(head["end_line"], 5)
            self.assertEqual(head["total_lines"], 1500)

            # Wide slice hitting byte limit truncates cleanly on UTF-8 boundary and resumes cleanly
            cut = window(big, limit=500, start_line=10, end_line=100, include_lines=True)
            self.assertTrue(cut["truncated"])
            self.assertNotIn("\ufffd", cut["text"])
            self.assertEqual(cut["start_line"], 10)
            self.assertLess(cut["end_line"], 100)
            self.assertGreater(cut["next_offset"], cut["offset"])
            cont = window(big, offset=cut["next_offset"], limit=500, include_lines=True)
            self.assertNotIn("\ufffd", cont["text"])
            self.assertTrue(full_text.startswith("".join(lines[:9]) + cut["text"] + cont["text"]))

            # Past EOF (with trailing newline and without trailing newline) and empty file
            past = window(big, start_line=2000, include_lines=True)
            self.assertEqual(past["text"], "")
            self.assertFalse(past["truncated"])
            self.assertIsNone(past["start_line"])
            self.assertIsNone(past["end_line"])
            self.assertEqual(past["total_lines"], 1500)

            no_nl = root / "no_nl.txt"
            no_nl.write_text("alpha\nbeta\ngamma", encoding="utf-8", newline="\n")
            past_no_nl = window(no_nl, start_line=4, include_lines=True)
            self.assertEqual(past_no_nl["text"], "")
            self.assertEqual(past_no_nl["total_lines"], 3)
            last_no_nl = window(no_nl, start_line=3, end_line=3, include_lines=True)
            self.assertEqual(last_no_nl["text"], "gamma")
            self.assertFalse(last_no_nl["truncated"])
            self.assertEqual(last_no_nl["start_line"], 3)
            self.assertEqual(last_no_nl["end_line"], 3)
            self.assertEqual(last_no_nl["total_lines"], 3)

            empty = root / "empty.txt"
            empty.write_bytes(b"")
            empty_res = window(empty, start_line=1, end_line=5, include_lines=True)
            self.assertEqual(
                empty_res,
                {"text": "", "offset": 0, "next_offset": 0, "bytes": 0, "truncated": False,
                 "start_line": None, "end_line": None, "total_lines": 0},
            )

            # Invalid parameter combinations
            for bad_kwargs in (
                {"start_line": 0},
                {"end_line": 0},
                {"start_line": -2},
                {"start_line": True},
                {"end_line": False},
                {"start_line": 10, "end_line": 5},
                {"offset": 10, "start_line": 1},
                {"offset": 10, "end_line": 5},
            ):
                with self.assertRaises(ValueError, msg=f"expected ValueError for {bad_kwargs}"):
                    window(big, **bad_kwargs)

    def test_local_and_ssh_remote_window_parity(self):
        remote_window = _load_remote_window()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample = root / "parity.txt"
            sample.write_text("".join(f"row {i:03d}: 汉字数据 {'z' * 40}\n" for i in range(1, 301)),
                              encoding="utf-8", newline="\n")
            empty = root / "empty.txt"
            empty.write_bytes(b"")

            cases = [
                (sample, {"include_lines": True}),
                (sample, {"start_line": 120, "end_line": 145, "include_lines": True}),
                (sample, {"start_line": 290, "include_lines": True}),
                (sample, {"end_line": 10, "include_lines": True}),
                (sample, {"start_line": 10, "end_line": 200, "limit": 333, "include_lines": True}),
                (sample, {"start_line": 500, "include_lines": True}),
                (sample, {"offset": 100, "limit": 250, "include_lines": True}),
                (empty, {"start_line": 1, "end_line": 3, "include_lines": True}),
            ]
            for path, kwargs in cases:
                self.assertEqual(
                    window(path, **kwargs),
                    remote_window(path, **kwargs),
                    msg=f"local vs ssh mismatch for {path.name} {kwargs}",
                )

            # Verify SSH worker forwarding sends new defaults and optional line bounds
            calls = []

            class _FakeSSH:
                def call(self, method, params, **_kw):
                    calls.append((method, params))
                    return {"text": "", "offset": 0, "next_offset": 0, "bytes": 0, "truncated": False}

            with tempfile.TemporaryDirectory() as art_tmp:
                worker = WorkspaceEnvironment(
                    ssh={"target": "dev@host", "folder": "/remote/repo", "os": "Linux"},
                    ssh_client=_FakeSSH(),
                    artifacts=Path(art_tmp),
                )
                try:
                    worker._operate({"type": "read", "path": "a.py", "start_line": 10, "end_line": 20}, {})
                    worker._operate({"type": "read", "path": "b.py"}, {})
                    worker._operate({"type": "output", "process_id": "p1"}, {})
                finally:
                    worker.close()

            self.assertEqual(
                calls[0],
                ("read", {"root": "/remote/repo", "path": "a.py", "offset": 0, "limit": 48000,
                          "start_line": 10, "end_line": 20}),
            )
            self.assertEqual(
                calls[1],
                ("read", {"root": "/remote/repo", "path": "b.py", "offset": 0, "limit": 48000}),
            )
            self.assertEqual(
                calls[2],
                ("proc_output", {"process_id": "p1", "offset": 0, "limit": 32000}),
            )

    def test_real_large_file_call_count_and_step_formatting(self):
        real_file = REPO_ROOT / "src" / "harness" / "tui" / "chat.py"
        self.assertTrue(real_file.is_file())
        raw_lines = real_file.read_bytes().decode("utf-8").splitlines(keepends=True)
        self.assertGreater(len(raw_lines), 1500)

        # Before: legacy 12KB byte paging to reach lines 1400..1500
        target_end_byte = len("".join(raw_lines[:1500]).encode("utf-8"))
        offset = 0
        legacy_calls = 0
        while offset < target_end_byte:
            chunk = window(real_file, offset=offset, limit=12000, include_lines=True)
            legacy_calls += 1
            offset = chunk["next_offset"]
            if not chunk["truncated"]:
                break

        # After: single line-range call
        sliced = window(real_file, start_line=1400, end_line=1500, include_lines=True)
        self.assertEqual(sliced["text"], "".join(raw_lines[1399:1500]))
        self.assertFalse(sliced["truncated"])
        self.assertEqual(sliced["start_line"], 1400)
        self.assertEqual(sliced["end_line"], 1500)
        self.assertEqual(sliced["total_lines"], len(raw_lines))
        self.assertGreaterEqual(legacy_calls, 5)

        # Downstream runtime events + TUI step label consume start_line/end_line directly
        rel = "src/harness/tui/chat.py"
        args = sanitize_skill_args("read", {"path": rel, "start_line": 1400, "end_line": 1500, "limit": 48000})
        summary = summarize_skill_result("read", {**sliced, "sha256": digest(real_file)})
        self.assertEqual(args["start_line"], 1400)
        self.assertEqual(args["end_line"], 1500)
        self.assertNotIn("text", summary)
        self.assertEqual(summary["start_line"], 1400)
        self.assertEqual(summary["end_line"], 1500)
        self.assertEqual(summary["total_lines"], len(raw_lines))
        self.assertEqual(
            _skill_label({"skill": "read", "args": args, "result": summary}),
            f"Read {rel}#L1400-1500",
        )


if __name__ == "__main__":
    unittest.main()
