"""Regression tests for Windows-safe atomic file I/O and idempotent model_file writes."""

from pathlib import Path
import tempfile
import threading
import tomllib
import unittest
from unittest.mock import patch

from helpers import SystemNamed
from harness import config, core, model_list, providers, settings
from harness.sdk import atomic_read_bytes, atomic_read_text, atomic_write
from harness_agent import cli as agent_cli
from harness_agent.memory import state as agent_state


class AtomicIOTests(unittest.TestCase):
    def test_atomic_read_retries_transient_permission_error_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.txt"
            atomic_write(path, "hello")
            real_read_bytes = Path.read_bytes
            calls = {"n": 0}

            def flaky_read(self_path):
                calls["n"] += 1
                if calls["n"] < 3:
                    raise PermissionError(13, "Permission denied", str(self_path))
                return real_read_bytes(self_path)

            with patch.object(core, "os", SystemNamed("nt")), \
                    patch.object(core.time, "sleep", lambda _s: None), \
                    patch.object(Path, "read_bytes", flaky_read):
                self.assertEqual(atomic_read_text(path), "hello")
            self.assertEqual(calls["n"], 3)

    def test_atomic_read_does_not_retry_on_posix_and_raises_persistent_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "locked.txt"
            atomic_write(path, "secret")
            calls = {"n": 0}

            def always_denied(self_path):
                calls["n"] += 1
                raise PermissionError(13, "Permission denied", str(self_path))

            with patch.object(core, "os", SystemNamed("posix")), \
                    patch.object(Path, "read_bytes", always_denied):
                with self.assertRaises(PermissionError):
                    atomic_read_bytes(path)
            self.assertEqual(calls["n"], 1)

            calls["n"] = 0
            with patch.object(core, "os", SystemNamed("nt")), \
                    patch.object(core.time, "sleep", lambda _s: None), \
                    patch.object(Path, "read_bytes", always_denied):
                with self.assertRaises(PermissionError):
                    atomic_read_bytes(path)
            self.assertEqual(calls["n"], core._NT_RETRY_ATTEMPTS)

    def test_model_file_skips_rewrite_when_identical_and_tolerates_same_content_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            choice = {"provider": "acp:antigravity", "model": "gemini-4-neon", "base_url": None}
            advanced = {"reasoning_effort": "medium"}

            with patch.object(core, "atomic_write", wraps=core.atomic_write) as write_spy:
                first = providers.model_file(choice, directory, advanced)
                self.assertEqual(write_spy.call_count, 1)
                second = providers.model_file(choice, directory, advanced)
                self.assertEqual(first, second)
                # Content-addressed file already matches: zero redundant writes.
                self.assertEqual(write_spy.call_count, 1)

            # Corrupt/modify the file externally -> model_file rewrites it.
            first.write_text("stale = true\n", encoding="utf-8")
            with patch.object(core, "atomic_write", wraps=core.atomic_write) as write_spy:
                providers.model_file(choice, directory, advanced)
                self.assertEqual(write_spy.call_count, 1)

            # Cold-cache Windows race: atomic_write raises PermissionError while another
            # writer already landed the exact same content.
            expected = first.read_bytes()
            first.unlink()

            def race_write(target, data, *, private=False):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
                raise PermissionError(13, "Permission denied", str(target))

            with patch.object(providers, "os", SystemNamed("nt")), \
                    patch.object(core, "atomic_write", side_effect=race_write):
                resolved = providers.model_file(choice, directory, advanced)
            self.assertEqual(resolved, first)
            self.assertEqual(resolved.read_bytes(), expected)

    def test_agent_model_config_returns_main_role_without_disk_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            entry = {
                "provider": "acp:antigravity",
                "model": "gemini-4-neon",
                "efforts": ["low", "medium", "high"],
                "enabled": True,
            }
            model_list.models(directory, {"action": "save", **entry})
            settings.write(directory, {"model": {"provider": "acp:antigravity", "model": "gemini-4-neon",
                                                 "reasoning_effort": "medium"}})
            with patch.object(agent_cli, "data", return_value=directory), \
                    patch.object(providers, "model_file", side_effect=AssertionError("must not touch disk")):
                cfg = agent_cli.model_config()

            expected_path = providers.model_file(
                model_list.select(directory, native=True),
                directory,
                {"reasoning_effort": "medium"},
            )
            with expected_path.open("rb") as stream:
                expected_main = tomllib.load(stream)["main"]
            self.assertEqual(cfg, expected_main)

    def test_readers_survive_transient_windows_permission_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            toml_path = directory / "sample.toml"
            atomic_write(toml_path, '[main]\nmodel = "demo"\n')
            json_path = directory / "meta.json"
            agent_state.save(json_path, {"title": "hello"})
            settings.write(directory, {"general": {"language": "zh"}})
            model_list.models(directory, {"action": "save", "provider": "acp:antigravity", "model": "gemini-4-neon"})

            real_read_bytes = Path.read_bytes
            seen: dict[str, int] = {}

            def once_denied(self_path):
                key = str(self_path)
                seen[key] = seen.get(key, 0) + 1
                if seen[key] == 1:
                    raise PermissionError(13, "Permission denied", key)
                return real_read_bytes(self_path)

            with patch.object(core, "os", SystemNamed("nt")), \
                    patch.object(core.time, "sleep", lambda _s: None), \
                    patch.object(Path, "read_bytes", once_denied):
                self.assertEqual(config.read_toml(toml_path)["main"]["model"], "demo")
                self.assertEqual(agent_state.read(json_path, {}), {"title": "hello"})
                self.assertEqual(settings.read(directory)["general"]["language"], "zh")
                self.assertEqual(model_list.models(directory)[0]["model"], "gemini-4-neon")

    def test_concurrent_atomic_write_and_reads_on_real_filesystem(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            meta_path = directory / "meta.json"
            agent_state.save(meta_path, {"seq": 0})
            choice = {"provider": "acp:antigravity", "model": "gemini-4-neon", "base_url": None}
            errors: list[BaseException] = []

            def writer():
                try:
                    for i in range(40):
                        agent_state.save(meta_path, {"seq": i})
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            def reader():
                try:
                    for _ in range(80):
                        row = agent_state.read(meta_path, None)
                        self.assertIsInstance(row, dict)
                        self.assertIn("seq", row)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            def model_worker():
                try:
                    for _ in range(40):
                        p = providers.model_file(choice, directory, {"reasoning_effort": "medium"})
                        parsed = config.read_toml(p)
                        self.assertEqual(parsed["main"]["model"], "gemini-4-neon")
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

            threads = [
                threading.Thread(target=writer),
                threading.Thread(target=reader),
                threading.Thread(target=reader),
                threading.Thread(target=model_worker),
                threading.Thread(target=model_worker),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
                self.assertFalse(t.is_alive())
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
