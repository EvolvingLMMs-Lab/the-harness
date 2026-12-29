"""Real target processes and the production worker/kernel contract; no model calls."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import helpers
from harness.core.worker import create_server
from harness.runtime.execution.kernel import Kernel, DEFAULT_BOOTSTRAP
from harness_workspace.worker import WorkspaceEnvironment
from harness.host.tasks import TaskHost, TaskServer
from harness.runtime.decision.model import ScriptedChat
from harness import settings


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.worker = WorkspaceEnvironment(self.root, self.base / "outputs")
        self.addCleanup(self.worker.close)
        self.observation = self.worker.reset("free", 0)

    def end(self, server, app):
        for conversation in server.conversations.values():
            conversation.close()
        # close() only asks: its thread still scores the episode at the worker and ends the
        # kernel, which app.close() and the removal of the folder would otherwise overtake.
        for thread in app._threads.values():
            thread.join(30)
        app.close()

    def operate(self, **command):
        return self.worker._call_tick(self.observation.episode_id, self.worker._cursor.step, command)["result"]

    def wait(self, identifier):
        process = self.worker.processes[identifier]
        self.assertTrue(process.done.wait(15))
        return process.result()

    def test_target_environment_output_and_nonzero_exit(self):
        result = self.operate(type="run", command=[sys.executable, "-c",
            "import os; print(os.getcwd()); print('PYTHONPATH' in os.environ); print('MIDDLE'); print('x'*20000); raise SystemExit(7)"])
        result = self.wait(result["process_id"])
        self.assertEqual(result["exit_code"], 7)
        raw = Path(result["output_file"]).read_text()
        self.assertIn(str(self.root), raw)
        self.assertIn("False", raw)
        self.assertNotIn("MIDDLE", result["output"]["text"])
        self.assertIn("MIDDLE", self.operate(type="output", process_id=result["process_id"])["text"])

    def test_file_conflict_and_root(self):
        created = self.operate(type="write", path="note.txt", text="first")
        self.assertEqual(self.operate(type="read", path="note.txt")["text"], "first")
        (self.root / "note.txt").write_text("user edit")
        result = self.operate(type="write", path="note.txt", text="overwrite", expected=created["sha256"])
        self.assertEqual(result["error"], "conflict")
        self.assertEqual((self.root / "note.txt").read_text(), "user edit")
        self.assertEqual(self.operate(type="read", path="../outside")["error"], "ValueError")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_new_file_gets_the_users_mode_and_a_replaced_one_keeps_its_own(self):
        umask = os.umask(0o022)
        os.umask(umask)
        self.operate(type="write", path="new.txt", text="one")
        self.assertEqual((self.root / "new.txt").stat().st_mode & 0o777, 0o666 & ~umask)
        script = self.root / "run.sh"
        script.write_text("echo one\n")
        script.chmod(0o750)
        self.operate(type="write", path="run.sh", text="echo two\n", expected=hashlib.sha256(b"echo one\n").hexdigest())
        self.assertEqual(script.stat().st_mode & 0o777, 0o750)

    def test_timeout_and_background_cleanup(self):
        started = self.operate(type="run", command=[sys.executable, "-c", "import time; time.sleep(60)"], timeout=.2)
        self.assertEqual(self.wait(started["process_id"])["status"], "timeout")
        background = self.operate(type="run", command=[sys.executable, "-c", "import time; time.sleep(60)"], timeout=60)
        self.worker.close()
        result = self.wait(background["process_id"])
        self.assertEqual(result["status"], "session_closed")
        self.assertIsNotNone(result["exit_code"])

    def test_stale_cursor_cannot_repeat_a_command(self):
        self.operate(type="write", path="a", text="one")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.worker._call_tick(self.observation.episode_id, 0, {"type":"write", "path":"b", "text":"two"})
        self.assertFalse((self.root / "b").exists())

    def test_kernel_controls_project_without_importing_it(self):
        (self.root / "harness.py").write_text("VALUE = 'target-only'\n")
        server = create_server(self.worker, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        kernel = Kernel(DEFAULT_BOOTSTRAP, {"endpoint": f"http://127.0.0.1:{server.server_address[1]}",
                        "episode_id": self.observation.episode_id, "embodiment":"workspace", "skills":["workspace"],
                        "isolation": {"sandbox":False}}, log_path=self.base / "kernel.log")
        self.addCleanup(kernel.close)
        code = f"r = run_command({[sys.executable, '-c', 'import harness; print(harness.VALUE)']!r}); print(r)"
        result = kernel.run(code, timeout=20)
        self.assertEqual(result["status"], "ok", result)
        self.assertIn("target-only", result["stdout"])
        self.assertIn("'exit_code': 0", result["stdout"])

    def test_native_host_binds_project_and_releases_processes(self):
        self.check_host_run()

    def test_pausing_a_pending_command_stops_the_real_process(self):
        server = create_server(self.worker, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        kernel = Kernel(DEFAULT_BOOTSTRAP, {"endpoint": f"http://127.0.0.1:{server.server_address[1]}",
                        "episode_id": self.observation.episode_id, "embodiment": "workspace", "skills": ["workspace"],
                        "isolation": {"sandbox": False}}, log_path=self.base / "pending.log")
        self.addCleanup(kernel.close)
        results = []
        command = [sys.executable, "-c", "import time; time.sleep(60)"]
        thread = threading.Thread(target=lambda: results.append(kernel.run(f"print(run_command({command!r}))", timeout=20)))
        thread.start()
        deadline = time.monotonic() + 5
        while not self.worker.processes and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertEqual(len(self.worker.processes), 1)
        kernel.pause()
        thread.join(15)
        self.assertFalse(thread.is_alive())
        process = next(iter(self.worker.processes.values()))
        self.assertTrue(process.done.wait(5))
        self.assertEqual(process.result()["status"], "cancelled")
        self.assertIsNotNone(process.process.poll())
        self.assertEqual(self.worker._cursor.step, 1)  # polling never redispatches the command

    def test_completed_reads_stream_evidence_without_growing_the_cell_reply(self):
        (self.root / "large.txt").write_text("BEGIN\n" + "x" * 40000 + "\nMIDDLE\n" + "y" * 19000)
        server = create_server(self.worker, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        records = []
        kernel = Kernel(DEFAULT_BOOTSTRAP, {"endpoint": f"http://127.0.0.1:{server.server_address[1]}",
                        "episode_id": self.observation.episode_id, "embodiment": "workspace", "skills": ["workspace"],
                        "isolation": {"sandbox": False}}, log_path=self.base / "reads.log", on_span=records.append)
        self.addCleanup(kernel.close)
        result = kernel.run("for _ in range(30):\n    r = read_file('large.txt', limit=64000)\n"
                            "assert 'MIDDLE' in r['text']\nprint(r['sha256'])", timeout=20)
        self.assertEqual(result["status"], "ok", result)
        self.assertLess(len(json.dumps(result)), 10000)
        receipts = [record for record in records if record.get("kind") == "execution_event"]
        self.assertEqual(len(receipts), 30)
        reference = receipts[-1]["execution"]["event"]["detail"]["evidence"]
        raw = json.loads(Path(reference["path"]).read_text(encoding="utf-8"))
        self.assertEqual(raw["text"], (self.root / "large.txt").read_bytes().decode("utf-8"))
        self.assertEqual(result["event_counts"], {"COMPLETED": 30})
        self.assertEqual(result["events"], [])

    def test_budget_ending_is_not_a_success_and_releases_processes(self):
        self.check_host_run(budget=True)

    def test_infinite_read_loop_can_be_interrupted_and_the_next_program_runs(self):
        (self.root / "data.txt").write_bytes(b"a" * 60000)
        server = create_server(self.worker, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        kernel = Kernel(DEFAULT_BOOTSTRAP, {"endpoint": f"http://127.0.0.1:{server.server_address[1]}",
                        "episode_id": self.observation.episode_id, "embodiment": "workspace", "skills": ["workspace"],
                        "isolation": {"sandbox": False}}, log_path=self.base / "loop.log")
        self.addCleanup(kernel.close)
        results = []
        thread = threading.Thread(target=lambda: results.append(kernel.run(
            "while True: read_file('data.txt', limit=64000)", timeout=20)))
        thread.start()
        deadline = time.monotonic() + 10
        while self.worker._cursor.step < 100 and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertGreaterEqual(self.worker._cursor.step, 100)
        kernel.pause()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(len(json.dumps(results[0])), 10000)
        self.assertIn(results[0]["status"], ("escalated", "error"))
        kernel.resume()
        self.assertEqual(kernel.run("print('next decision')", timeout=5)["stdout"].strip(), "next decision")

    def test_target_output_limit_retains_partial_output_and_stops_process(self):
        with mock.patch("harness_workspace.worker.OUTPUT_LIMIT", 10000):
            result = self.operate(type="run", command=[sys.executable, "-c",
                                  "import sys\nwhile True: sys.stdout.write('x' * 1000); sys.stdout.flush()"])
            ended = self.wait(result["process_id"])
        self.assertEqual(ended["status"], "output_limit")
        self.assertIsNotNone(ended["exit_code"])
        self.assertEqual(Path(ended["output_file"]).stat().st_size, 10000)

    def test_host_runs_from_a_symlinked_data_directory(self):
        target = self.base / "real-host"
        target.mkdir()
        alias = self.base / "host-alias"
        try:
            alias.symlink_to(target, target_is_directory=True)
        except OSError as error:
            # (Windows without the privilege to make links.)
            self.skipTest(f"this account cannot make a symbolic link: {error}")
        self.check_host_run(host_directory=alias)

    def check_host_run(self, budget=False, host_directory=None):
        # Real host -> pool -> worker subprocess -> kernel -> target, with only model replies scripted.
        with mock.patch.dict(os.environ, {settings.KEY: "test-no-network", "HARNESS_HOME": str(self.base / "home")}), \
                mock.patch("harness_workspace.host.environment_python", return_value=sys.executable):
            (self.base / "home/libraries/project").mkdir(parents=True)
            chat = ScriptedChat([
                "<python>\nuntil(None)\nexpect('nothing', lambda: True)\n"
                "situations(('nothing happens to the agent', 'it writes one file and starts one process'))\n"
                "print(write_file('result.txt', 'native target'))\n"
                f"print(start_process({[sys.executable, '-c', 'import time; time.sleep(60)']!r}))\n</python>",
                "<finish>Wrote the requested file.</finish>"])
            app = TaskHost(host_directory or self.base / "host", chat=chat, verifier=ScriptedChat([]))
            app.settings.update({"learning": {"mode": "frozen"}, "limits": {"agent_depth": 0}})
            server = TaskServer(("127.0.0.1", 0), app, token="test")
            try:
                run = app.start(server, "Write result.txt", agent="harness", folder=str(self.root),
                                budget={"max_model_calls": 1} if budget else None)
                conversation = server.conversations[run]
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if conversation.status == "ERROR" or conversation.kernel is not None and chat.calls == (1 if budget else 2) and conversation.waiting_since is not None:
                        break
                    time.sleep(.05)
                # The turn is over (an answer, or the budget): the conversation waits until it is closed.
                self.assertEqual(conversation.status, "IDLE", (Path(conversation.directory) / "events.jsonl").read_text()[-6000:])
                conversation.close()
                app._threads[run].join(15)
                deadline = time.monotonic() + 15
                while app.workspaces.of(run) is not None and time.monotonic() < deadline:
                    time.sleep(.05)
                self.assertEqual(conversation.status, "FINISHED", (Path(conversation.directory) / "events.jsonl").read_text()[-6000:])
                self.assertEqual((self.root / "result.txt").read_text(), "native target")
                self.assertEqual(conversation.workspace_kind, "project")
                self.assertEqual(conversation.summary["status"], "budget_exhausted" if budget else "finished")
                self.assertIsNone(conversation.summary["success"])
                trace_records = [json.loads(line) for line in
                                 (Path(conversation.directory) / "events.jsonl").read_text().splitlines()]
                executions = [row["execution"] for row in trace_records if row["event"] == "execution_event"]
                self.assertEqual(len(executions), 2)
                written = json.loads(Path(executions[0]["event"]["detail"]["evidence"]["path"]).read_text())
                self.assertEqual(written["sha256"], hashlib.sha256(b"native target").hexdigest())
                evidence = Path(conversation.directory) / "artifacts/evidence"
                records = [json.loads(line) for line in (evidence / "index.jsonl").read_text().splitlines()]
                ended = [row for row in records if row["kind"] == "process_end"]
                self.assertEqual(len(ended), 1)
                result = json.loads((evidence / ended[0]["payload"]).read_text())
                self.assertEqual(result["status"], "session_closed")
                self.assertIsNotNone(result["exit_code"])

            finally:
                self.end(server, app)
                server.server_close()

    def test_workspace_task_runs_without_reflex_or_purpose_ceremony(self):
        with mock.patch.dict(os.environ, {settings.KEY: "test-no-network", "HARNESS_HOME": str(self.base / "home")}), \
                mock.patch("harness_workspace.host.environment_python", return_value=sys.executable):
            (self.base / "home/libraries/project").mkdir(parents=True)
            seen_systems = []

            class RecordingScripted(ScriptedChat):
                def complete(self, system, messages):
                    seen_systems.append(system)
                    return super().complete(system, messages)

            command = [sys.executable, "-c", 'print("gpu-ok")']
            chat = RecordingScripted([
                f"<python>\nres = run_command({command!r})\n"
                "print(res['output']['text'].strip())\n</python>",
                "GPU check complete: gpu-ok.",
            ])
            app = TaskHost(self.base / "host-direct", chat=chat, verifier=ScriptedChat([]))
            app.settings.update({"learning": {"mode": "frozen"}, "limits": {"agent_depth": 0}})
            server = TaskServer(("127.0.0.1", 0), app, token="test")
            try:
                run = app.start(server, "Check GPU status", agent="harness", folder=str(self.root))
                conversation = server.conversations[run]
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if conversation.status == "ERROR" or (conversation.kernel is not None and chat.calls == 2 and conversation.waiting_since is not None):
                        break
                    time.sleep(.05)
                self.assertEqual(conversation.status, "IDLE", (Path(conversation.directory) / "events.jsonl").read_text()[-6000:])
                self.assertEqual(conversation.config.runtime.get("reflex_method"), "optional")
                self.assertEqual(conversation.config.runtime.get("purpose"), "optional")
                self.assertEqual(conversation.config.runtime.get("turn_grace_seconds"), 30.0)
                self.assertEqual(conversation.summary["model_calls"], 2)
                self.assertEqual(conversation.summary["cells"], 1)
                self.assertEqual(conversation.result, "GPU check complete: gpu-ok.")
                self.assertTrue(seen_systems)
                self.assertNotIn("A program that says neither is not started.", seen_systems[0])
                self.assertNotIn("set_reflex is refused until you have.", seen_systems[0])
                self.assertIn("set_reflex(", seen_systems[0])
                self.assertIn("until(", seen_systems[0])
            finally:
                self.end(server, app)
                server.server_close()

    def test_workspace_read_operations_bypass_act_gate_under_strict_mode(self):
        (self.root / "info.txt").write_text("hello read\n", encoding="utf-8")
        server = create_server(self.worker, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        kernel = Kernel(DEFAULT_BOOTSTRAP, {
            "endpoint": f"http://127.0.0.1:{server.server_address[1]}",
            "episode_id": self.observation.episode_id,
            "embodiment": "workspace",
            "skills": ["workspace"],
            "purpose": "required",
            "reflex_method": "required",
            "isolation": {"sandbox": False},
        }, log_path=self.base / "strict-reads.log")
        self.addCleanup(kernel.close)
        # Pure read succeeds even with strict purpose/reflex gates enabled and no situations/expect.
        read_res = kernel.run("until(None)\nprint(read_file('info.txt')['text'].strip())", timeout=20)
        self.assertEqual(read_res["status"], "ok", read_res)
        self.assertIn("hello read", read_res["stdout"])
        # State-changing write is still gated by situations/expect when strict mode is explicitly enabled.
        write_res = kernel.run("until(None)\nwrite_file('blocked.txt', 'nope')", timeout=20)
        self.assertEqual(write_res["status"], "error", write_res)
        self.assertIn("situations(", write_res.get("error", ""))
        self.assertFalse((self.root / "blocked.txt").exists())

    def test_workspace_prompt_features_and_documentation_gaps(self):
        from harness.runtime.decision.prompts import assemble_prompt, documentation_gaps, features_for
        from harness.runtime.execution.skills import load_skills

        strict = features_for({"contract": "native"}, embodiment="workspace")
        self.assertIn("strict_reflex", strict)
        self.assertIn("strict_purpose", strict)

        relaxed = features_for({"contract": "native", "reflex_method": "optional", "purpose": "optional"},
                               embodiment="workspace")
        self.assertNotIn("strict_reflex", relaxed)
        self.assertNotIn("strict_purpose", relaxed)

        pack_dir = Path(__file__).resolve().parents[1] / "packages/workspace/prompts/workspace"
        ws_skill = load_skills()["workspace"].for_embodiment("workspace")
        exported = {name: "workspace" for name in ws_skill.public if name != "finish"}
        gaps = documentation_gaps(pack_dir, ["workspace"], exported, features=relaxed)
        self.assertEqual(gaps, {"missing": [], "stray": []})
        prompt_text = assemble_prompt(pack_dir, ["workspace"], features=relaxed, embodiment="workspace")
        self.assertIn("Do not build reflexes or call guide(\"tree\")", prompt_text)
        self.assertNotIn("An action with no expect before it in the program is refused.", prompt_text)
        strict_text = assemble_prompt(pack_dir, ["workspace"], features=strict, embodiment="workspace")
        self.assertIn("An action with no expect before it in the program is refused.", strict_text)
        self.assertIn("set_reflex is refused until you have.", strict_text)

    def test_workspace_prepare_error_ends_stream_and_observe_without_hanging(self):
        from harness.host import Host

        with mock.patch.dict(os.environ, {settings.KEY: "test-no-network", "HARNESS_HOME": str(self.base / "home")}):
            (self.base / "home/libraries/project").mkdir(parents=True)
            app = TaskHost(self.base / "host-prep-fail", chat=ScriptedChat([]), verifier=ScriptedChat([]))
            app.settings.update({"learning": {"mode": "frozen"}, "limits": {"agent_depth": 0}})
            server = TaskServer(("127.0.0.1", 0), app, token="test")
            srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
            srv_thread.start()
            try:
                with mock.patch.object(app.workspaces, "acquire", side_effect=RuntimeError("Target worker exited")):
                    host = Host(f"http://127.0.0.1:{server.server_address[1]}", "test")
                    conv = host.task("Check GPU status", "project", folder=str(self.root))
                    seen = []

                    def _watch():
                        for row in conv.records():
                            seen.append(row)

                    t = threading.Thread(target=_watch, daemon=True)
                    t.start()
                    t.join(10)
                    self.assertFalse(t.is_alive(), "Conversation stream hung after workspace prepare error")
                    state = conv.describe()
                    self.assertEqual(state["status"], "ERROR")
                    summary_path = Path(server.conversations[conv.run].directory) / "summary.json"
                    self.assertTrue(summary_path.is_file())
                    saved = json.loads(summary_path.read_text(encoding="utf-8"))
                    self.assertEqual(saved["status"], "error")
                    self.assertIn("Target worker exited", saved.get("error", ""))
                    self.assertFalse(saved.get("open", False))
            finally:
                for conversation in list(server.conversations.values()):
                    conversation.close()
                app.close()
                server.shutdown()
                server.server_close()


    def test_target_environment_inherits_dev_vars_and_scrubs_secrets_and_controller(self):
        from harness_workspace.worker import target_environment

        sample = {
            "PATH": "/usr/bin",
            "SSH_AUTH_SOCK": "/tmp/agent.sock",
            "GIT_SSH": "C:\\Git\\ssh.exe",
            "HTTPS_PROXY": "http://127.0.0.1:7890",
            "VIRTUAL_ENV": "/tmp/venv",
            "PAGER": "less",
            "GCM_INTERACTIVE": "auto",
            "PYTHONPATH": "/controller/src",
            "PYTHONHOME": "/controller/py",
            "HARNESS_HOME": "/home/.harness",
            "OPENROUTER_API_KEY": "sk-secret",
            "AWS_SECRET_ACCESS_KEY": "aws-secret",
            "GITHUB_TOKEN": "ghp-secret",
            "DB_PASSWORD": "pw",
            "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/creds.json",
        }
        clean = target_environment(sample, overrides={"CUSTOM_VAR": "1"})
        for kept in ("PATH", "SSH_AUTH_SOCK", "GIT_SSH", "HTTPS_PROXY", "VIRTUAL_ENV", "CUSTOM_VAR"):
            self.assertIn(kept, clean)
        for scrubbed in ("PYTHONPATH", "PYTHONHOME", "HARNESS_HOME", "OPENROUTER_API_KEY",
                         "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "DB_PASSWORD", "GOOGLE_APPLICATION_CREDENTIALS"):
            self.assertNotIn(scrubbed, clean)
        # Headless workspace commands default to non-interactive Git/GCM/pager fail-fast
        self.assertEqual(clean.get("GIT_TERMINAL_PROMPT"), "0")
        self.assertEqual(clean.get("GCM_INTERACTIVE"), "never")
        self.assertEqual(clean.get("GIT_PAGER"), "cat")
        self.assertEqual(clean.get("PAGER"), "cat")
        self.assertEqual(clean.get("GH_PAGER"), "cat")
        self.assertEqual(clean.get("SSH_ASKPASS_REQUIRE"), "never")
        # Per-call explicit overrides still win
        custom = target_environment(sample, overrides={"PAGER": "more"})
        self.assertEqual(custom.get("PAGER"), "more")

    def test_workspace_opening_state_reports_shell_and_git_snapshot(self):
        import subprocess
        from harness.runtime.decision.messages import state_text
        from harness_workspace.worker import WorkspaceEnvironment

        # Non-git folder: reports shell, omits git
        plain = WorkspaceEnvironment(folder=str(self.root), artifacts=str(self.base / "art-plain"))
        self.addCleanup(plain.close)
        obs_plain = plain.reset("free", 0)
        self.assertEqual(obs_plain.state["shell"], "powershell" if os.name == "nt" else "/bin/sh")
        self.assertNotIn("git", obs_plain.state)
        rendered_plain = state_text(obs_plain.state, "workspace")
        self.assertIn('"shell":', rendered_plain)

        # Real git repo: reports branch, short head, dirty count and changed preview
        repo = self.base / "git-repo"
        repo.mkdir()
        git_env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.com",
                   "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.com"}
        subprocess.run(["git", "init", "-b", "demo-branch"], cwd=str(repo), env=git_env, check=True, capture_output=True)
        (repo / "tracked.txt").write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "add", "tracked.txt"], cwd=str(repo), env=git_env, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), env=git_env, check=True, capture_output=True)
        (repo / "dirty.txt").write_text("untracked\n", encoding="utf-8")

        ws = WorkspaceEnvironment(folder=str(repo), artifacts=str(self.base / "art-git"))
        self.addCleanup(ws.close)
        obs = ws.reset("free", 0)
        git_info = obs.state.get("git")
        self.assertIsInstance(git_info, dict)
        self.assertEqual(git_info["branch"], "demo-branch")
        self.assertEqual(len(git_info["head"]), 7)
        self.assertEqual(git_info["dirty"], 1)
        self.assertEqual(git_info["changed"], ["dirty.txt"])
        rendered = state_text(obs.state, "workspace")
        self.assertIn('"demo-branch"', rendered)
        self.assertIn('"dirty.txt"', rendered)

    def test_git_snapshot_keeps_paths_that_contain_spaces(self):
        import subprocess
        from harness_workspace.worker import _git_snapshot

        repo = self.base / "git-spaces"
        repo.mkdir()
        git_env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "t@example.com",
                   "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "t@example.com"}
        subprocess.run(["git", "init", "-b", "main"], cwd=str(repo), env=git_env, check=True, capture_output=True)
        (repo / "my notes.txt").write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "add", "my notes.txt"], cwd=str(repo), env=git_env, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), env=git_env, check=True, capture_output=True)
        (repo / "my notes.txt").write_text("v2\n", encoding="utf-8")   # modified, type "1"
        (repo / "a draft.md").write_text("draft\n", encoding="utf-8")  # untracked, type "? "

        snap = _git_snapshot(repo, git_env)
        self.assertIsInstance(snap, dict)
        self.assertEqual(snap["dirty"], 2)
        # Full paths kept, not truncated at the space to "notes.txt" / "draft.md".
        self.assertIn("my notes.txt", snap["changed"])
        self.assertIn("a draft.md", snap["changed"])

    def test_project_workspaces_run_in_process_beyond_legacy_four_worker_cap(self):
        from harness.core.remote import RemoteEnvironment

        with mock.patch.dict(os.environ, {settings.KEY: "test-no-network", "HARNESS_HOME": str(self.base / "home")}):
            app = TaskHost(self.base / "host-unlimited", chat=ScriptedChat([]), verifier=ScriptedChat([]))
            self.addCleanup(app.close)
            self.assertEqual(app.settings.get()["workspace"]["workers"], 0)
            acquired = []
            try:
                started = time.monotonic()
                for idx in range(8):
                    proj = self.base / f"proj-{idx}"
                    proj.mkdir()
                    (proj / "id.txt").write_text(f"workspace-{idx}", encoding="utf-8")
                    opts, meta = app.workspaces.bind("project", self.base / f"run-{idx}", {"folder": str(proj)})
                    self.assertEqual(meta["backend"], "trusted-local")
                    worker = app.workspaces.acquire(f"run-{idx}", "project", options=opts)
                    self.assertIsNone(worker.process, "project workspace should run in-process, not as a subprocess")
                    self.assertIsNotNone(getattr(worker, "_server", None))
                    acquired.append((f"run-{idx}", worker))
                # 8 in-process project workspaces must start promptly without blocking on any 4-slot cap.
                self.assertLess(time.monotonic() - started, 5.0)
                for idx, (_, worker) in enumerate(acquired):
                    client = RemoteEnvironment(worker.endpoint, timeout=5, approval_key=worker.approval_key)
                    try:
                        client.tools()
                        obs = client.reset("free", 0)
                        res = client.call("tick", episode_id=obs.episode_id, step=0,
                                          command={"type": "read", "path": "id.txt"}, action_id=f"r-{idx}")
                        self.assertEqual(res["result"]["text"], f"workspace-{idx}")
                    finally:
                        client.close()
            finally:
                for run_id, _ in acquired:
                    app.workspaces.release(run_id)
            provider = app.workspaces.provider("project")
            self.assertEqual(provider.pool.workers, [])

    def test_resident_conversation_eviction_frees_capped_pool_slot(self):
        with mock.patch.dict(os.environ, {settings.KEY: "test-no-network", "HARNESS_HOME": str(self.base / "home")}):
            (self.base / "home/libraries/project").mkdir(parents=True)
            app = TaskHost(self.base / "host-evict", chat=ScriptedChat([]), verifier=ScriptedChat([]))
            app.settings.update({"learning": {"mode": "frozen"}, "limits": {"agent_depth": 0}, "workspace": {"workers": 1}})
            server = TaskServer(("127.0.0.1", 0), app, token="test")
            self.addCleanup(server.server_close)
            self.addCleanup(app.close)

            conv1, prep1, rel1 = app.build_conversation(
                server, self.base / "resident-1", workspace="project", folder=str(self.root),
                chat=ScriptedChat(["Done 1."]), allow_environments=False, allow_agents=False,
            )
            ready1 = threading.Event()
            done1 = threading.Event()
            conv1.trace.subscribe(lambda row: ready1.set() if row.get("event") == "state" and row.get("reason") == "ready" else None)
            conv1.on_turn_done = lambda reason, result: done1.set()

            def _run1():
                try:
                    prep1()
                    conv1.run()
                finally:
                    rel1()

            t1 = threading.Thread(target=_run1, daemon=True)
            t1.start()
            self.assertTrue(ready1.wait(15), "first resident conversation did not reach ready")
            # Before its first turn completes, waiting_since must remain None so it is not evicted prematurely.
            self.assertIsNone(conv1.waiting_since)

            conv1.send_message("hello 1")
            self.assertTrue(done1.wait(15), "first resident conversation did not finish turn 1")
            deadline = time.monotonic() + 5
            while conv1.waiting_since is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIsNotNone(conv1.waiting_since)

            # A second resident conversation on the 1-slot pool must evict idle conv1 instead of deadlocking.
            conv2, prep2, rel2 = app.build_conversation(
                server, self.base / "resident-2", workspace="project", folder=str(self.root),
                chat=ScriptedChat(["Done 2."]), allow_environments=False, allow_agents=False,
            )
            ready2 = threading.Event()
            done2 = threading.Event()
            conv2.trace.subscribe(lambda row: ready2.set() if row.get("event") == "state" and row.get("reason") == "ready" else None)
            conv2.on_turn_done = lambda reason, result: done2.set()

            def _run2():
                try:
                    prep2()
                    conv2.run()
                finally:
                    rel2()

            t2 = threading.Thread(target=_run2, daemon=True)
            t2.start()
            try:
                self.assertTrue(ready2.wait(15), "second resident conversation timed out instead of evicting idle conv1")
                t1.join(10)
                self.assertFalse(t1.is_alive())
                self.assertTrue(getattr(conv1, "parked", False))
                conv2.send_message("hello 2")
                self.assertTrue(done2.wait(15))
                self.assertEqual(conv2.result, "Done 2.")
            finally:
                conv1.close()
                conv2.close()
                t1.join(10)
                t2.join(10)
            self.assertEqual(app._resident_runs, {})

    def test_http_servers_suppress_client_disconnect_errors_but_log_real_errors(self):
        import io
        from harness.host.http import Server, _FilesServer
        from harness.core.worker import _WorkerServer

        srv = Server(("127.0.0.1", 0), self.base, token="test")
        files_srv = _FilesServer(("127.0.0.1", 0), lambda *a, **kw: None)
        worker_srv = _WorkerServer(("127.0.0.1", 0), lambda *a, **kw: None)
        self.addCleanup(srv.server_close)
        self.addCleanup(files_srv.server_close)
        self.addCleanup(worker_srv.server_close)

        for instance in (srv, files_srv, worker_srv):
            for exc_cls in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                buf = io.StringIO()
                with mock.patch("sys.stderr", buf):
                    try:
                        raise exc_cls("client closed socket")
                    except OSError:
                        instance.handle_error(None, ("127.0.0.1", 12345))
                self.assertEqual(buf.getvalue(), "", f"{type(instance).__name__} logged {exc_cls.__name__}")

            buf = io.StringIO()
            with mock.patch("sys.stderr", buf):
                try:
                    raise RuntimeError("real server bug")
                except RuntimeError:
                    instance.handle_error(None, ("127.0.0.1", 12345))
            self.assertIn("real server bug", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
