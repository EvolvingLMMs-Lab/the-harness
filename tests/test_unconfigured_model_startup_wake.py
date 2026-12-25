"""Fail-before / pass-after regression tests for unconfigured-model startup wake & error attribution:

1. `model_ready()` returns False on a fresh data directory with no models.json and no
   OPENROUTER_API_KEY (without creating models.json or falling back to OpenRouter defaults),
   and returns False when an enabled API provider lacks its required key.
2. `model_ready()` returns True when an ACP agent, keyless local provider (ollama/custom),
   or keyed API provider is enabled; `Service.make()` respects main-chat model overrides
   over the identity default (matching `_model(MAIN)` precedence).
3. `Service.make(identity)` sets `orient_on_start=False` when no model is ready, suppresses
   `trigger_initial_orientation()`, and once a real model is saved, calling
   `trigger_initial_orientation()` on the same `Life` consumes `world.ready` exactly once.
4. Restart recovery with persisted `waiting[MAIN]=[world.ready]` and queued `wake` jobs
   defers orientation while unready (zero errors, preserves `world.ready`), then consumes
   `world.ready` exactly once after a model becomes ready.
5. Directly constructed `Life(identity)` with `model=None` reports `_has_ready_model() is False`.
6. `classify_error()` classifies missing `*_API_KEY` / unconfigured model errors as
   non-recoverable `config_error` without misclassifying HTTP 429 rate limits mentioning
   `OPENROUTER_API_KEY` or turning `Missing API key: set OPENROUTER_API_KEY` into `auth_error`.
7. Error attribution records the newly requested Model B (not stale Model A from a reused
   session) when switching models fails during initialization, and extracts both `model` and
   `provider` from `resolve_entry()` when `model_config_fn()` raises.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

_ROOT = Path(__file__).resolve().parents[1]
for _p in (
    str(_ROOT / "tests"),
    str(_ROOT / "src"),
    str(_ROOT / "packages" / "agent"),
    str(_ROOT / "packages" / "app"),
    str(_ROOT / "packages" / "external-agents"),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from harness import providers
from harness.runtime.decision.model import USAGE, ChatReply
from harness_agent import cli as agent_cli
from harness_agent.memory.state import Identity
from harness_agent.places.chats import Chats, MAIN
from harness_agent.runtime.life import Job, Life, Service
from harness_agent.tree.policy_compiler import classify_error


def _clean_env(data_dir: Path, home_dir: Path, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    for key in providers.KEY_NAMES:
        env.pop(key, None)
    env["HARNESS_DATA"] = str(data_dir)
    env["HARNESS_HOME"] = str(home_dir)
    env.update(extra)
    return env


def _drain_inbox(life: Life, timeout: float = 5.0) -> None:
    """Synchronize with `life._loop` without fixed sleeps by injecting a harmless barrier."""
    done = threading.Event()
    orig_route = life._route_waiting

    def _wrapped(chat):
        if chat == "__sync_barrier__":
            done.set()
            return
        return orig_route(chat)

    life._route_waiting = _wrapped
    try:
        life.inbox.put(("route_waiting", "__sync_barrier__"))
        if not done.wait(timeout=timeout):
            raise AssertionError("timed out waiting for life._loop barrier")
    finally:
        life._route_waiting = orig_route


def _wait_for(predicate, *, timeout: float = 5.0, interval: float = 0.02):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    return predicate()


class _RecordingChat:
    def __init__(self, model: str, provider: str = "ollama", *, on_call: threading.Event | None = None):
        self.model = model
        self.provider = provider
        self.calls: list[tuple[str, list]] = []
        self._on_call = on_call

    def complete(self, system, messages, **_kw):
        self.calls.append((str(system or ""), list(messages or ())))
        if self._on_call is not None:
            self._on_call.set()
        return ChatReply(text="<done>quiet</done>", usage=dict(USAGE))


class TestUnconfiguredModelStartupWake(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.home_dir = self.root / "home"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.home_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _make_fake_server(self):
        return SimpleNamespace(
            server_address=("127.0.0.1", 8780),
            token="test-token",
            conversations=SimpleNamespace(resolve=lambda _rid: None),
        )

    def test_01_model_ready_false_when_fresh_or_missing_key(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            # Fresh install: no models.json, no [model], no OPENROUTER_API_KEY.
            self.assertFalse(agent_cli.model_ready())
            self.assertFalse((self.data_dir / "models.json").exists())

            # Enabled OpenRouter entry in models.json, still without OPENROUTER_API_KEY.
            (self.data_dir / "models.json").write_text(
                json.dumps([
                    {
                        "provider": "openrouter",
                        "model": "deepseek/deepseek-v4.1-flash",
                        "base_url": None,
                        "name": "DeepSeek",
                        "enabled": True,
                    }
                ]),
                encoding="utf-8",
            )
            self.assertFalse(agent_cli.model_ready())

            # Whitespace-only key is still not ready.
            os.environ["OPENROUTER_API_KEY"] = "   "
            self.assertFalse(agent_cli.model_ready())

    def test_02_model_ready_true_and_service_respects_main_chat_override(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            (self.data_dir / "models.json").write_text(
                json.dumps([
                    {
                        "provider": "ollama",
                        "model": "qwen3:8b",
                        "base_url": None,
                        "name": "Qwen3",
                        "enabled": True,
                    },
                    {
                        "provider": "openrouter",
                        "model": "deepseek/deepseek-v4.1-flash",
                        "base_url": None,
                        "name": "DeepSeek",
                        "enabled": True,
                    },
                    {
                        "provider": "acp:antigravity",
                        "model": "gemini-4-neon",
                        "base_url": None,
                        "name": "Gemini 4 Neon",
                        "enabled": True,
                    },
                ]),
                encoding="utf-8",
            )
            (self.data_dir / "config.toml").write_text(
                '[model]\nprovider = "acp:antigravity"\nmodel = "gemini-4-neon"\n',
                encoding="utf-8",
            )
            self.assertTrue(agent_cli.model_ready())
            self.assertTrue(agent_cli.model_ready("ollama/qwen3:8b"))
            self.assertFalse(agent_cli.model_ready("openrouter/deepseek/deepseek-v4.1-flash"))

            # Identity default is ready (ollama), but MAIN chat explicitly overrides to unkeyed OpenRouter.
            ident = Identity("main-override")
            ident.set_setting("model", "ollama/qwen3:8b")
            Chats(ident).update(MAIN, model="openrouter/deepseek/deepseek-v4.1-flash")

            svc = Service(self._make_fake_server())
            life = svc.make(ident)
            try:
                self.assertFalse(life.orient_on_start)
                self.assertFalse(life._has_ready_model(MAIN))
            finally:
                life.close()
                svc.close()

        # OpenRouter with OPENROUTER_API_KEY set in env is ready.
        data3 = self.root / "data_or"
        data3.mkdir()
        with mock.patch.dict(
            os.environ,
            _clean_env(data3, self.home_dir, OPENROUTER_API_KEY="sk-or-test-key"),
            clear=True,
        ):
            self.assertTrue(agent_cli.model_ready())

    def test_03_service_make_defers_orientation_then_runs_once_when_model_configured(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            ident = Identity("default")
            svc = Service(self._make_fake_server())
            life = svc.make(ident)
            try:
                self.assertFalse(life.orient_on_start)
                life.start()
                _drain_inbox(life)

                records = life.chats.read(MAIN, after=0, limit=50)
                self.assertEqual([r for r in records if r.get("event") == "error"], [])
                self.assertFalse(life._oriented)

                # Calling trigger_initial_orientation() before a model is configured stays a no-op.
                self.assertFalse(life.trigger_initial_orientation())
                _drain_inbox(life)
                self.assertFalse(life._oriented)

                # Now configure a real keyless model and bind a deterministic test chat to observe
                # the actual world.ready turn end-to-end on the SAME Life instance.
                (self.data_dir / "models.json").write_text(
                    json.dumps([
                        {
                            "provider": "ollama",
                            "model": "qwen3:8b",
                            "base_url": None,
                            "name": "Qwen3",
                            "enabled": True,
                        }
                    ]),
                    encoding="utf-8",
                )
                (self.data_dir / "config.toml").write_text(
                    '[model]\nprovider = "ollama"\nmodel = "qwen3:8b"\n',
                    encoding="utf-8",
                )
                called = threading.Event()
                stub = _RecordingChat("qwen3:8b", "ollama", on_call=called)
                life.runner_factory = None
                life.model_factory = lambda *_a, **_kw: stub

                self.assertTrue(life.trigger_initial_orientation())
                self.assertTrue(called.wait(timeout=5.0))
                self.assertTrue(_wait_for(lambda: MAIN not in life.busy and not life.waiting.get(MAIN) and not life._queued))
                self.assertTrue(life._oriented)
                self.assertEqual(len(stub.calls), 1)
                prompt_blob = "\n".join(str(m.get("content") or "") for m in stub.calls[0][1] if isinstance(m, dict))
                self.assertEqual(prompt_blob.count("world.ready"), 1)
                self.assertEqual(
                    [r for r in life.chats.read(MAIN, after=0, limit=50) if r.get("event") == "error"],
                    [],
                )

                # Idempotent: subsequent trigger_initial_orientation() is a no-op.
                self.assertFalse(life.trigger_initial_orientation())
            finally:
                life.close()
                svc.close()

    def test_04_restart_recovery_defers_persisted_world_ready_until_model_ready_then_runs_once(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            ident = Identity("restart-recover")
            world_ev = {
                "kind": "world.ready",
                "scope": "world",
                "place": None,
                "time": 1700000000.0,
                "addressed": False,
                "data": {"first_start": True, "has_user_profile": False, "has_memory": False, "places": []},
            }
            # Simulate persisted pre-fix state: queued wake + waiting world.ready + oriented=True.
            (ident.directory / "life-state.json").write_text(
                json.dumps({
                    "paused": False,
                    "queue": [{
                        "id": "wake-old-1",
                        "kind": "wake",
                        "chat": MAIN,
                        "why": ["initial world observation"],
                        "whose": "own",
                        "queued": 1700000000.1,
                        "trigger_events": [world_ev],
                    }],
                    "held": [],
                    "waiting": {MAIN: [world_ev]},
                    "oriented": True,
                }),
                encoding="utf-8",
            )

            # Restart 1: still no model configured -> doomed wake dropped, world.ready preserved, 0 errors.
            svc1 = Service(self._make_fake_server())
            life1 = svc1.make(ident)
            try:
                life1.start()
                _drain_inbox(life1)
                self.assertEqual(
                    [r for r in life1.chats.read(MAIN, after=0, limit=50) if r.get("event") == "error"],
                    [],
                )
                self.assertEqual(len(life1.waiting.get(MAIN) or ()), 1)
                self.assertEqual(life1.waiting[MAIN][0].get("kind"), "world.ready")
                self.assertEqual(life1._queued, {})
            finally:
                life1.close()
                svc1.close()

            # Restart 2: model is now configured -> preserved world.ready runs exactly once.
            (self.data_dir / "models.json").write_text(
                json.dumps([
                    {
                        "provider": "ollama",
                        "model": "qwen3:8b",
                        "base_url": None,
                        "name": "Qwen3",
                        "enabled": True,
                    }
                ]),
                encoding="utf-8",
            )
            (self.data_dir / "config.toml").write_text(
                '[model]\nprovider = "ollama"\nmodel = "qwen3:8b"\n',
                encoding="utf-8",
            )
            svc2 = Service(self._make_fake_server())
            life2 = svc2.make(ident)
            called = threading.Event()
            stub = _RecordingChat("qwen3:8b", "ollama", on_call=called)
            life2.runner_factory = None
            life2.model_factory = lambda *_a, **_kw: stub
            life2.blank_llm_fn = lambda *_a, **_k: ""   # growth after the wake asks a model of its own
            try:
                life2.start()
                self.assertTrue(called.wait(timeout=5.0))
                self.assertTrue(_wait_for(lambda: MAIN not in life2.busy and not life2.waiting.get(MAIN) and not life2._queued))
                self.assertEqual(len(stub.calls), 1)
                prompt_blob = "\n".join(str(m.get("content") or "") for m in stub.calls[0][1] if isinstance(m, dict))
                self.assertEqual(prompt_blob.count("world.ready"), 1)
                self.assertFalse(life2.trigger_initial_orientation())
            finally:
                life2.close()
                svc2.close()

            # Restart 3: model is ALREADY ready and BOTH queue + waiting contain world.ready ->
            # must consume world.ready exactly once (zero duplicate wakes, zero KeyError).
            ident3 = Identity("restart-both-ready")
            (ident3.directory / "life-state.json").write_text(
                json.dumps({
                    "paused": False,
                    "queue": [{
                        "id": "wake-both-1",
                        "kind": "wake",
                        "chat": MAIN,
                        "why": ["initial world observation"],
                        "whose": "own",
                        "queued": 1700000000.1,
                        "trigger_events": [world_ev],
                    }],
                    "held": [],
                    "waiting": {MAIN: [world_ev]},
                    "oriented": True,
                }),
                encoding="utf-8",
            )
            svc3 = Service(self._make_fake_server())
            life3 = svc3.make(ident3)
            called3 = threading.Event()
            stub3 = _RecordingChat("qwen3:8b", "ollama", on_call=called3)
            life3.runner_factory = None
            life3.model_factory = lambda *_a, **_kw: stub3
            life3.blank_llm_fn = lambda *_a, **_k: ""   # growth after the wake asks a model of its own
            try:
                life3.start()
                self.assertTrue(called3.wait(timeout=5.0))
                self.assertTrue(_wait_for(lambda: MAIN not in life3.busy and not life3.waiting.get(MAIN) and not life3._queued))
                _drain_inbox(life3)
                self.assertEqual(len(stub3.calls), 1)
                prompt_blob3 = "\n".join(str(m.get("content") or "") for m in stub3.calls[0][1] if isinstance(m, dict))
                self.assertEqual(prompt_blob3.count("world.ready"), 1)
            finally:
                life3.close()
                svc3.close()

    def test_05_direct_life_without_model_factory_reports_not_ready(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            ident = Identity("no-factory")
            life = Life(ident)
            try:
                self.assertFalse(life._has_ready_model())
                life.alive = True
                self.assertFalse(life.trigger_initial_orientation())
            finally:
                life.close()
            # Even with an explicit model_ready returning True, missing model_factory stays not ready.
            life_cb = Life(ident, model=None, model_ready=lambda: True)
            try:
                self.assertFalse(life_cb._has_ready_model())
            finally:
                life_cb.close()

    def test_06_error_classification_config_vs_rate_limit_vs_auth(self):
        # Missing API key / unconfigured backend -> non-recoverable config_error.
        for msg in (
            "Set OPENROUTER_API_KEY before selecting the openrouter backend",
            "Missing API key: set OPENROUTER_API_KEY",
            "Missing OPENROUTER_API_KEY",
            "OPENROUTER_API_KEY is not set",
            "the persistent agent requires an enabled language model",
            "openai_chat requires base_url.",
        ):
            with self.subTest(msg=msg):
                kind, recoverable = classify_error(ValueError(msg), code="ValueError")
                self.assertEqual(kind, "config_error")
                self.assertFalse(recoverable)

        # HTTP 429 rate limits (even mentioning *_API_KEY or "token limit") stay recoverable rate_limit.
        for msg in (
            "HTTP 429 rate limit for OPENROUTER_API_KEY",
            "HTTP 429: token limit per minute exceeded",
        ):
            with self.subTest(msg=msg):
                kind429, rec429 = classify_error(RuntimeError(msg), code="HTTPError")
                self.assertEqual(kind429, "rate_limit")
                self.assertTrue(rec429)

        # Real auth rejections (including request IDs containing '429') stay non-recoverable auth_error.
        for msg in (
            "HTTP 401 Unauthorized: invalid API key",
            "HTTP 401 Unauthorized (request id 4297)",
        ):
            with self.subTest(msg=msg):
                kind401, rec401 = classify_error(RuntimeError(msg))
                self.assertEqual(kind401, "auth_error")
                self.assertFalse(rec401)

    def test_07_model_switch_init_failure_attributes_new_model_not_previous_session_model(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            (self.data_dir / "models.json").write_text(
                json.dumps([
                    {
                        "provider": "ollama",
                        "model": "qwen3:8b",
                        "base_url": None,
                        "name": "Qwen3",
                        "enabled": True,
                    },
                    {
                        "provider": "openrouter",
                        "model": "deepseek/deepseek-v4.1-flash",
                        "base_url": None,
                        "name": "DeepSeek",
                        "enabled": True,
                    },
                ]),
                encoding="utf-8",
            )
            (self.data_dir / "config.toml").write_text(
                '[model]\nprovider = "ollama"\nmodel = "qwen3:8b"\n',
                encoding="utf-8",
            )
            ident = Identity("switch-fail")
            model_a = _RecordingChat("qwen3:8b", "ollama")

            def _factory(name=None, **_kw):
                if name and "openrouter" in str(name):
                    raise ValueError("Set OPENROUTER_API_KEY before selecting the openrouter backend")
                return model_a

            life = Life(
                ident,
                model=_factory,
                model_config=lambda name=None: agent_cli.model_config(name or ident.model_entry()),
                orient_on_start=False,
            )
            try:
                life.start()
                # Turn 1 succeeds on Model A and caches Session with session.chat == model_a.
                job1 = Job("owner", MAIN, text="hello on model A")
                life._submit(job1)
                self.assertTrue(job1.done.wait(timeout=5.0))
                self.assertIn(MAIN, life.sessions)
                self.assertIs(life.sessions[MAIN].chat, model_a)

                # Switch MAIN chat to Model B (OpenRouter without API key), then run Turn 2.
                life.chats.update(MAIN, model="openrouter/deepseek/deepseek-v4.1-flash")
                job2 = Job("owner", MAIN, text="hello on model B")
                life._submit(job2)
                self.assertTrue(job2.done.wait(timeout=5.0))

                errors = [r for r in life.chats.read(MAIN, after=0, limit=50) if r.get("event") == "error"]
                self.assertEqual(len(errors), 1)
                # Must attribute Model B (openrouter/deepseek), NOT stale Model A (ollama/qwen3:8b).
                self.assertEqual(errors[0].get("model"), "deepseek/deepseek-v4.1-flash")
                self.assertEqual(errors[0].get("provider"), "openrouter")
                self.assertEqual(errors[0].get("job_kind"), "owner")
                self.assertEqual(job2.result.get("error_kind"), "config_error")
                self.assertFalse(job2.result.get("error_recoverable"))
            finally:
                life.close()

    def test_08_error_model_info_resolves_both_model_and_provider_when_model_config_raises(self):
        with mock.patch.dict(os.environ, _clean_env(self.data_dir, self.home_dir), clear=True):
            (self.data_dir / "models.json").write_text(
                json.dumps([
                    {
                        "provider": "openrouter",
                        "model": "deepseek/deepseek-v4.1-flash",
                        "base_url": None,
                        "name": "DeepSeek",
                        "enabled": True,
                    }
                ]),
                encoding="utf-8",
            )
            (self.data_dir / "config.toml").write_text(
                '[model]\nprovider = "openrouter"\nmodel = "deepseek/deepseek-v4.1-flash"\n',
                encoding="utf-8",
            )
            ident = Identity("resolve-fallback")

            def _boom(_name=None):
                raise RuntimeError("transient config error")

            life = Life(ident, model=lambda *_a, **_kw: None, model_config=_boom, orient_on_start=False)
            try:
                info = life._resolve_target_model_info(MAIN)
                self.assertEqual(info, {"model": "deepseek/deepseek-v4.1-flash", "provider": "openrouter"})
                # Explicit empty target_info snapshot is preserved (never re-reads later config).
                self.assertEqual(life._error_model_info(MAIN, target_info={}, model_bound=False), {})
            finally:
                life.close()


if __name__ == "__main__":
    unittest.main()
