"""End-to-end SSOT contract tests for per-identity & global default reasoning effort
and model options (`agent.reasoning_effort`, `agent.model_options`, `model.model_options`)."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import helpers  # noqa: F401
from harness import cli as core_cli, model_list, providers, settings as core_settings
from harness.host.tasks import TaskHost
from harness.problems import Problem
from harness_agent import cli as agent_cli, host as agent_host
from harness_agent.memory.state import Identity
from harness_agent.runtime.life import Life, resolve_chat_model_settings


def _seed_models(data_dir: Path) -> tuple[dict, dict, dict]:
    """Create three representative model entries:
    - `grok`: ACP model with efforts [low, medium, high, xhigh] + options [context, fast]
    - `claude`: ACP model with efforts [medium, high] + options [thinking, context, fast]
    - `plain`: API model with NO efforts and NO options
    """
    rows = model_list.models(data_dir, {
        "action": "save",
        "provider": "acp:cursor",
        "model": "grok-4.7",
        "name": "Grok 4.7",
        "efforts": ["low", "medium", "high", "xhigh"],
        "effort_default": "high",
        "effort_labels": {"xhigh": "Extra High"},
        "options": [
            {"id": "context", "name": "Context", "category": "model_config", "default": "256k",
             "options": [{"value": "256k", "name": "256K"}, {"value": "500k", "name": "500K"}]},
            {"id": "fast", "name": "Fast", "category": "model_config", "default": "false",
             "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "Fast"}]},
        ],
    })
    grok = next(r for r in rows if r["model"] == "grok-4.7")

    rows = model_list.models(data_dir, {
        "action": "save",
        "provider": "acp:cursor",
        "model": "claude-opus-5",
        "name": "Claude Opus 5",
        "efforts": ["medium", "high"],
        "options": [
            {"id": "thinking", "name": "Thinking", "category": "thought_level", "default": "false",
             "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "On"}]},
            {"id": "context", "name": "Context", "category": "model_config", "default": "300k",
             "options": [{"value": "300k", "name": "300K"}, {"value": "1m", "name": "1M"}]},
            {"id": "fast", "name": "Fast", "category": "speed", "default": "false",
             "options": [{"value": "false", "name": "Off"}, {"value": "true", "name": "Fast"}]},
        ],
    })
    claude = next(r for r in rows if r["model"] == "claude-opus-5")

    rows = model_list.models(data_dir, {
        "action": "save",
        "provider": "custom",
        "model": "plain-llm",
        "base_url": "http://127.0.0.1:1234/v1",
        "name": "Plain LLM",
        "efforts": [],
    })
    plain = next(r for r in rows if r["model"] == "plain-llm")
    # Set grok as global default model
    providers.save(data_dir, {"provider": "acp:cursor", "model": "grok-4.7"})
    return grok, claude, plain


class SettingsSchemaAndCliMapTests(unittest.TestCase):
    def test_map_kind_defaults_validation_widgets_pages_and_cli_parsing(self):
        # defaults() returns fresh dicts so mutating does not pollute SCHEMA
        d1 = core_settings.defaults()
        d2 = core_settings.defaults()
        self.assertEqual(d1["model"]["model_options"], {})
        d1["model"]["model_options"]["fast"] = "true"
        self.assertEqual(d2["model"]["model_options"], {})

        # check() accepts None, drops empty/"default", validates keys/lengths/bounds
        self.assertEqual(core_settings.check("model", "model_options", None), {})
        self.assertEqual(
            core_settings.check("model", "model_options", {"context": "1m", "fast": "true", "drop1": "", "drop2": "default", "drop3": None}),
            {"context": "1m", "fast": "true"},
        )
        with self.assertRaises(ValueError):
            core_settings.check("model", "model_options", ["not-a-dict"])
        with self.assertRaises(ValueError):
            core_settings.check("model", "model_options", {"bad key!": "1"})
        with self.assertRaises(ValueError):
            core_settings.check("model", "model_options", {"k": "x" * 129})
        with self.assertRaises(ValueError):
            core_settings.check("model", "model_options", {f"k{i}": "v" for i in range(33)})

        # Widgets & pages SSOT
        desc = core_settings.described()
        self.assertEqual(desc["model"]["reasoning_effort"]["widget"], "effort")
        self.assertEqual(desc["model"]["model_options"]["widget"], "model_options")
        self.assertEqual(desc["model"]["model_options"]["page"], "model")
        self.assertEqual(desc["model"]["model_options"]["title"], {"en": "Model options", "zh": "模型选项"})
        self.assertEqual(desc["agent"]["reasoning_effort"]["widget"], "effort")
        self.assertEqual(desc["agent"]["reasoning_effort"]["page"], "profile")
        self.assertEqual(desc["agent"]["reasoning_effort"]["scope"], "identity")
        self.assertEqual(desc["agent"]["model_options"]["widget"], "model_options")
        self.assertEqual(desc["agent"]["model_options"]["page"], "profile")
        self.assertEqual(desc["agent"]["model_options"]["scope"], "identity")

        # Generic map kind widget fallback
        generic = core_settings.Setting({}, "map", (0, 8), "generic map")
        self.assertEqual(core_settings.widget_of("custom", "extra", generic), "map")

        # CLI _value_of("map", ...)
        self.assertEqual(core_cli._value_of("map", ""), {})
        self.assertEqual(core_cli._value_of("map", "{}"), {})
        self.assertEqual(core_cli._value_of("map", '{"context":"1m","fast":"true"}'), {"context": "1m", "fast": "true"})
        self.assertEqual(core_cli._value_of("map", "context=1m, fast=true"), {"context": "1m", "fast": "true"})
        with self.assertRaises(core_cli.UsageError):
            core_cli._value_of("map", "not_a_pair")
        with self.assertRaises(core_cli.UsageError):
            core_cli._value_of("map", "[1, 2]")

        # Settings TOML round-trip
        with tempfile.TemporaryDirectory() as tmp:
            store = core_settings.Settings(Path(tmp))
            store.update({"model": {"model_options": {"context": "500k", "fast": "true"}}})
            self.assertEqual(store.get()["model"]["model_options"], {"context": "500k", "fast": "true"})
            store.update({"model": {"model_options": {}}})
            self.assertEqual(store.get()["model"]["model_options"], {})


class BackendThreeTierResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.data_dir), "HARNESS_DATA": str(self.data_dir)})
        self.env.start()
        self.grok, self.claude, self.plain = _seed_models(self.data_dir)
        self.ident = Identity("neon", root=self.data_dir / "agents", create=True)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_filter_model_options_and_taskhost_llm_and_config(self):
        # Safe filter silently drops unknown keys/values and models with no options
        self.assertEqual(
            model_list.filter_model_options(self.grok, {"context": "500k", "thinking": "true", "fast": "bad", "empty": ""}),
            {"context": "500k"},
        )
        self.assertEqual(model_list.filter_model_options(self.plain, {"context": "500k", "fast": "true"}), {})

        store = core_settings.Settings(self.data_dir)
        store.update({"model": {"reasoning_effort": "xhigh", "model_options": {"context": "500k", "thinking": "true"}}})

        host = TaskHost(self.data_dir)
        llm = host.llm()
        self.assertEqual(llm["effort"], "xhigh")
        # `thinking` is unsupported on grok and must be safely filtered out
        self.assertEqual(llm["model_options"], {"context": "500k"})

        # TaskHost.config: explicit effort="default" overrides global "xhigh"
        cfg_default = host.config(kind="none", effort="default")
        self.assertNotIn("reasoning_effort", cfg_default.main)
        self.assertEqual(cfg_default.main.get("model_options"), {"context": "500k"})

        # agent_cli.model_config honors explicit effort="default" and model_options override
        role_inherited = agent_cli.model_config(self.grok["id"])
        self.assertEqual(role_inherited.get("reasoning_effort"), "xhigh")
        self.assertEqual(role_inherited.get("model_options"), {"context": "500k"})

        role_override = agent_cli.model_config(self.grok["id"], effort="default", model_options={"fast": "true"})
        self.assertNotIn("reasoning_effort", role_override)
        self.assertEqual(role_override.get("model_options"), {"fast": "true"})

        # Unsupported global effort on claude ("xhigh" not in [medium, high]) resets to default
        role_claude = agent_cli.model_config(self.claude["id"])
        self.assertNotIn("reasoning_effort", role_claude)

    def test_canonical_3tier_resolution_identity_and_chat_overrides(self):
        store = core_settings.Settings(self.data_dir)
        store.update({"model": {"reasoning_effort": "high", "model_options": {"context": "500k", "fast": "true"}}})

        # Tier 3: identity follows global default model, effort & options
        self.assertEqual(
            resolve_chat_model_settings(self.ident, {}, directory=self.data_dir),
            (None, "high", {"context": "500k", "fast": "true"}),
        )

        # Tier 2: identity sets effort="xhigh" and overrides fast="false" (inherits context="500k")
        self.ident.set_setting("reasoning_effort", "xhigh", "agent")
        self.ident.set_setting("model_options", {"fast": "false"}, "agent")
        info = self.ident.to_dict()
        self.assertEqual(info["effort"], "xhigh")
        self.assertEqual(info["model_options"], {"fast": "false"})
        self.assertEqual(
            resolve_chat_model_settings(self.ident, {}, directory=self.data_dir),
            (None, "xhigh", {"context": "500k", "fast": "false"}),
        )

        # Tier 2 explicit "default" overrides global "high"
        self.ident.set_setting("reasoning_effort", "default", "agent")
        self.assertEqual(
            resolve_chat_model_settings(self.ident, {}, directory=self.data_dir)[1],
            "default",
        )
        self.ident.set_setting("reasoning_effort", "xhigh", "agent")

        # Tier 1: chat explicit effort="default" overrides identity "xhigh", chat options overlay identity
        self.assertEqual(
            resolve_chat_model_settings(self.ident, {"effort": "default", "model_options": {"context": "256k"}}, directory=self.data_dir),
            (None, "default", {"context": "256k", "fast": "false"}),
        )

        # Chat switches to a different model (claude) -> effort resets to "" and NO global/identity options bleed
        self.assertEqual(
            resolve_chat_model_settings(self.ident, {"model": self.claude["id"]}, directory=self.data_dir),
            (self.claude["id"], "", {}),
        )
        # Chat switches to claude with its own options -> kept cleanly
        self.assertEqual(
            resolve_chat_model_settings(
                self.ident,
                {"model": self.claude["id"], "effort": "medium", "model_options": {"thinking": "true", "context": "1m"}},
                directory=self.data_dir,
            ),
            (self.claude["id"], "medium", {"thinking": "true", "context": "1m"}),
        )

        # Identity sets its own agent.model (claude) -> global grok options do NOT bleed
        self.ident.set_setting("model", self.claude["id"], "agent")
        self.ident.set_setting("reasoning_effort", "medium", "agent")
        self.ident.set_setting("model_options", {"thinking": "true"}, "agent")
        self.assertEqual(
            resolve_chat_model_settings(self.ident, {}, directory=self.data_dir),
            (self.claude["id"], "medium", {"thinking": "true"}),
        )

class HostAgentSettingsPruningAndValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.env = mock.patch.dict(os.environ, {"HARNESS_HOME": str(self.data_dir), "HARNESS_DATA": str(self.data_dir)})
        self.env.start()
        self.grok, self.claude, self.plain = _seed_models(self.data_dir)
        self.ident = Identity("default", root=self.data_dir / "agents", create=True)
        self.life = Life(self.ident)
        service = SimpleNamespace(life=lambda _id=None: self.life)
        self.server = SimpleNamespace(background={"agent": service})

    def tearDown(self):
        self.life.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_an_identity_takes_an_effort_that_only_its_model_has(self):
        """A level beyond the standard ones (a provider's own ID) is saved for an identity whose model offers it, as the
        global setting and a chat take it; it is read back; and one that no model has is refused as before."""
        from harness import settings

        rows = model_list.models(self.data_dir, {"action": "save", "provider": "acp:codex-acp", "model": "gpt-codex",
                                                 "efforts": ["low", "high", "max", "ultra", "persistent"]})
        codex = next(row for row in rows if row["model"] == "gpt-codex")
        agent_host.settings(self.server, {"identity": "default", "key": "agent.model", "value": codex["id"]})
        for level in ("ultra", "persistent", "max"):
            self.assertEqual(settings.check("model", "reasoning_effort", level), level)   # the global one takes it
            saved = agent_host.settings(self.server, {"identity": "default", "key": "agent.reasoning_effort", "value": level})
            self.assertEqual((saved["own"]["agent.reasoning_effort"], saved["values"]["agent.reasoning_effort"]), (level, level))
            self.assertEqual(Identity("default", root=self.data_dir / "agents", create=False).settings()["reasoning_effort"], level)
        for level in ("sometimes", "xhigh"):   # no model has the first; this model has not the second
            with self.assertRaises(Problem) as refused:
                agent_host.settings(self.server, {"identity": "default", "key": "agent.reasoning_effort", "value": level})
            self.assertEqual(refused.exception.code, "setting_value")
        for value in ("sometimes", "bad level", 3, ["ultra"]):
            with self.assertRaisesRegex(ValueError, "agent.reasoning_effort"):
                settings.check("agent", "reasoning_effort", value)
        # Another model without the level: the identity's own one is dropped, as for any level.
        switched = agent_host.settings(self.server, {"identity": "default", "key": "agent.model", "value": self.claude["id"]})
        self.assertNotIn("agent.reasoning_effort", switched["own"])
        with self.assertRaises(Problem):
            agent_host.settings(self.server, {"identity": "default", "key": "agent.reasoning_effort", "value": "ultra"})

    def test_host_settings_validates_and_prunes_on_model_switch(self):
        # Set valid effort & options on grok (effective global default)
        res = agent_host.settings(self.server, {"identity": "default", "key": "agent.reasoning_effort", "value": "xhigh"})
        self.assertEqual(res["values"]["agent.reasoning_effort"], "xhigh")

        res = agent_host.settings(
            self.server,
            {"identity": "default", "key": "agent.model_options", "value": {"context": "500k", "fast": "true"}},
        )
        self.assertEqual(res["values"]["agent.model_options"], {"context": "500k", "fast": "true"})

        # Reject unsupported effort and option value
        with self.assertRaises(Problem) as bad_eff:
            agent_host.settings(self.server, {"identity": "default", "key": "agent.reasoning_effort", "value": "max"})
        self.assertEqual(bad_eff.exception.code, "setting_value")

        with self.assertRaises(Problem) as bad_opt:
            agent_host.settings(
                self.server,
                {"identity": "default", "key": "agent.model_options", "value": {"context": "999k"}},
            )
        self.assertEqual(bad_opt.exception.code, "setting_value")

        # Switching agent.model to claude prunes xhigh (unsupported) and context="500k" (unsupported), keeping fast="true"
        switched = agent_host.settings(
            self.server,
            {"identity": "default", "key": "agent.model", "value": self.claude["id"]},
        )
        self.assertNotIn("agent.reasoning_effort", switched["own"])
        self.assertEqual(switched["values"]["agent.reasoning_effort"], "")
        self.assertEqual(switched["values"]["agent.model_options"], {"fast": "true"})

        # Switching agent.model to plain (no efforts, no options) unsets model_options cleanly
        switched_plain = agent_host.settings(
            self.server,
            {"identity": "default", "key": "agent.model", "value": self.plain["id"]},
        )
        self.assertNotIn("agent.model_options", switched_plain["own"])
        self.assertEqual(switched_plain["values"]["agent.model_options"], {})

        # _first_settings accepts reasoning_effort and model_options
        extracted = agent_host._first_settings({
            "model": self.grok["id"],
            "reasoning_effort": "xhigh",
            "model_options": {"context": "500k"},
        })
        self.assertEqual(extracted["agent.reasoning_effort"], "xhigh")
        self.assertEqual(extracted["agent.model_options"], {"context": "500k"})


if __name__ == "__main__":
    unittest.main()
