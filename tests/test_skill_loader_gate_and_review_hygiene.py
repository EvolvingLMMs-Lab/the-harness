"""Regression and contract tests for:
1. Pre-admission `stage_entries` loader gate in `learn_skill` (`script_path` and `code`) and `approve`.
2. Per-entry startup isolation in `TaskRun._activate_library` so one broken learned skill never
   silently disables valid sibling learned skills.
3. Quiet-review and dreaming memory-limit retry & near-limit (`>= 1600` chars) split hygiene.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (registers workspace package source paths)
from harness.host.tasks import TaskHost, TaskServer
from harness.runtime.decision.model import ScriptedChat
from harness.runtime.execution.noenv import NoEnvironment
from harness.runtime.learning.learner import Learner, candidate
from harness.runtime.learning.library import Library
from harness_agent.places.chats import MAIN
from harness_agent.memory.learning import NEAR_LIMIT_SCOPED_CHARS, REVIEW, TOPOLOGY_CONSOLIDATE
from harness_agent.runtime.life import Job, Life
from harness_agent.memory.state import Identity


_BAD_MODULE_CALL_CODE = (
    "import re\n\n"
    "TOKEN_RE = re.compile(r'[a-z]+')\n\n"
    "def main(event=None, text='', **kwargs):\n"
    "    return {'tokens': TOKEN_RE.findall(str(text))}\n"
)

_CLEAN_FUNCTION_CALL_CODE = (
    "import re\n\n"
    "def main(event=None, text='', **kwargs):\n"
    "    token_re = re.compile(r'[a-z]+')\n"
    "    return {'tokens': token_re.findall(str(text))}\n"
)

_TOKEN_TEST = "assert main(text='abc 123 def') == {'tokens': ['abc', 'def']}\n"


class SkillLoaderGateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self.project = self.root / "proj"
        self.project.mkdir()
        self.identity = Identity("neon")
        self.life = Life(self.identity, orient_on_start=False)
        row = self.life.connect("folder", folder=str(self.project), title="Project", proactive="do")
        self.place_id = row["id"]
        self.chat = f"place-{self.place_id}"
        self.life.chats.ensure(self.chat, kind="place", title="Project", place=self.place_id)

    def tearDown(self):
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def test_learn_skill_script_path_rejects_module_level_re_compile_and_keeps_library_clean(self):
        script = self.project / "scripts" / "bad_regex.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(_BAD_MODULE_CALL_CODE, encoding="utf-8")
        test_file = self.project / "scripts" / "test_bad_regex.py"
        test_file.write_text(_TOKEN_TEST, encoding="utf-8")

        res = self.life._learn_skill_action(
            self.chat,
            {
                "name": "bad_regex",
                "description": "Tokenize text with module-level regex",
                "script_path": "scripts/bad_regex.py",
                "test_path": "scripts/test_bad_regex.py",
            },
        )
        self.assertEqual(res.get("failed"), "bad_regex")
        self.assertIsNone(res.get("learned"))
        self.assertFalse(res.get("loader_gate", {}).get("ok"))
        self.assertIn("re.compile", res.get("why", ""))
        self.assertIn("inside functions", res.get("why", ""))
        self.assertEqual(res.get("error"), res.get("why"))

        # Library and skills folder must stay completely clean (nothing admitted or persisted).
        self.assertFalse((self.identity.library / "skills" / "bad_regex.py").exists())
        self.assertFalse((self.identity.library / "tests" / "bad_regex.py").exists())
        self.assertFalse((self.identity.library / "candidates" / "skills" / "bad_regex.py").exists())
        self.assertNotIn("skills/bad_regex.py", self.life.learning.learner().index())
        self.assertFalse((self.life.learning.skills_root / "bad_regex").exists())

    def test_learn_skill_inline_code_rejects_module_level_call_and_top_level_if_guard(self):
        res_call = self.life._learn_skill_action(
            self.chat,
            {
                "name": "inline_bad_regex",
                "description": "Inline module-level re.compile",
                "code": _BAD_MODULE_CALL_CODE,
                "test": _TOKEN_TEST,
            },
        )
        self.assertEqual(res_call.get("failed"), "inline_bad_regex")
        self.assertIn("re.compile", res_call.get("why", ""))
        self.assertFalse((self.identity.library / "skills" / "inline_bad_regex.py").exists())

        res_if = self.life._learn_skill_action(
            self.chat,
            {
                "name": "inline_bad_if",
                "description": "Has top-level if guard",
                "code": (
                    "def main(event=None, **kwargs):\n"
                    "    return {'ok': True}\n\n"
                    "if __name__ == '__main__':\n"
                    "    main()\n"
                ),
                "test": "assert main()['ok'] is True\n",
            },
        )
        self.assertEqual(res_if.get("failed"), "inline_bad_if")
        self.assertIn("unsupported initialization", res_if.get("why", ""))
        self.assertFalse((self.identity.library / "skills" / "inline_bad_if.py").exists())

    def test_learn_skill_clean_variant_passes_loader_gate_and_admits_via_script_and_code(self):
        script = self.project / "scripts" / "clean_regex.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(_CLEAN_FUNCTION_CALL_CODE, encoding="utf-8")
        test_file = self.project / "scripts" / "test_clean_regex.py"
        test_file.write_text(_TOKEN_TEST, encoding="utf-8")

        res_script = self.life._learn_skill_action(
            self.chat,
            {
                "name": "clean_regex_script",
                "description": "Tokenize text with function-scoped regex",
                "script_path": "scripts/clean_regex.py",
                "test_path": "scripts/test_clean_regex.py",
            },
        )
        self.assertEqual(res_script.get("learned"), "clean_regex_script")
        self.assertTrue((self.identity.library / "skills" / "clean_regex_script.py").exists())
        self.assertTrue((self.life.learning.skills_root / "clean_regex_script" / "program.py").exists())

        res_code = self.life._learn_skill_action(
            self.chat,
            {
                "name": "clean_regex_inline",
                "description": "Inline function-scoped regex",
                "code": _CLEAN_FUNCTION_CALL_CODE,
                "test": _TOKEN_TEST,
            },
        )
        self.assertEqual(res_code.get("learned"), "clean_regex_inline")
        self.assertTrue((self.identity.library / "skills" / "clean_regex_inline.py").exists())

    def test_approve_also_enforces_loader_gate_on_waiting_candidate(self):
        learner = self.life.learning.learner()
        bad_item = candidate("skill", "waiting_bad", _BAD_MODULE_CALL_CODE, _TOKEN_TEST, source="passive", origin="model")
        learner.admit(bad_item, "proposed", pending=True)
        approved = self.life.learning.approve("waiting_bad")
        self.assertFalse(approved.get("approved"))
        self.assertIn("re.compile", approved.get("why", ""))
        self.assertFalse((self.identity.library / "skills" / "waiting_bad.py").exists())


class StartupPerEntryIsolationTests(unittest.TestCase):
    """Real TaskHost + TaskRun + Kernel verifying startup isolates a pre-existing broken learned
    skill while loading all valid learned and hand-written siblings."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.data_dir = self.root / "data"
        self.data_dir.mkdir()
        self.library = self.root / "library"
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.data_dir),
                "OPENROUTER_API_KEY": "test-no-network",
            },
        )
        self._env.start()
        os.environ.pop("HARNESS_LEARNING_ADMISSION", None)

        orig_call = NoEnvironment.call

        def profiled(environment, name, /, **arguments):
            ans = orig_call(environment, name, **arguments)
            if name == "profile":
                return {**ans, "physical": False}
            return ans

        self._profile_patch = mock.patch.object(NoEnvironment, "call", profiled)
        self._profile_patch.start()
        self.chat = ScriptedChat([])
        self.app = TaskHost(self.data_dir, chat=self.chat)
        self.app.settings.update({"learning": {"admission": "own_test"}})
        self.server = TaskServer(("127.0.0.1", 0), self.app, token="test")

    def tearDown(self):
        self.server.server_close()
        self.app.close()
        self._profile_patch.stop()
        self._env.stop()
        self._tmp.cleanup()

    def _admit_direct(self, learner: Learner, name: str, code: str, test: str, *, origin: str = "model"):
        entry = candidate("skill", name, code, test, source="passive", origin=origin)
        proof = {
            "revision": entry.revision().revision,
            "conditions": {"method": "own_test", "ok": True},
        }
        learner.admit(entry, "provisional", proof=proof, why="pre-existing entry on disk")
        return entry

    def _run_once(self, replies: list[str], *, learn: str = "off"):
        self.chat.replies = list(replies)
        self.chat.calls = 0
        run_id = self.app.start(
            self.server,
            "verify library isolation",
            workspace="none",
            library={"path": str(self.library), "learn": learn},
        )
        conv = self.server.conversations[run_id]
        deadline = time.monotonic() + 60
        while conv.status not in ("FINISHED", "ERROR") and conv.waiting_since is None and time.monotonic() < deadline:
            time.sleep(0.05)
        status = (conv.summary or {}).get("status")
        conv.close()
        if run_id in self.app._threads:
            self.app._threads[run_id].join(30)
        run_dir = self.app.conversations_dir / Path(run_id).name
        records = [json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        outputs = [r["result"]["stdout"] for r in records if r["event"] == "cell"]
        return status, records, manifest, outputs

    def test_startup_isolates_bad_learned_skill_while_valid_siblings_still_load(self):
        learner = Learner(self.library, {"learn": "on"}, create=True)
        # 1. Valid hand-written skill
        self._admit_direct(
            learner,
            "hand_add",
            "def hand_add(a, b):\n    return a + b\n",
            "assert hand_add(1, 2) == 3\n",
            origin="hand",
        )
        # 2. Pre-existing broken learned skill (e.g. written on older build before loader gate)
        self._admit_direct(
            learner,
            "bad_compiled",
            "import re\nBAD_RE = re.compile(r'x+')\ndef bad_compiled(s):\n    return BAD_RE.findall(s)\n",
            "assert bad_compiled('xx') == ['xx']\n",
            origin="model",
        )
        # 3. Valid learned sibling skills (alphabetically before AND after bad_compiled)
        self._admit_direct(
            learner,
            "alpha_good",
            "def alpha_good(x):\n    return x * 3\n",
            "assert alpha_good(4) == 12\n",
            origin="model",
        )
        self._admit_direct(
            learner,
            "zeta_good",
            "import re\ndef zeta_good(s):\n    return re.compile(r'[0-9]+').findall(s)\n",
            "assert zeta_good('a1b23') == ['1', '23']\n",
            origin="model",
        )

        probe = (
            "<python>\n"
            "until(None)\n"
            "expect('nothing', lambda: True)\n"
            "print('HAND', 'hand_add' in globals(), hand_add(2, 5) if 'hand_add' in globals() else None)\n"
            "print('ALPHA', 'alpha_good' in globals(), alpha_good(7) if 'alpha_good' in globals() else None)\n"
            "print('ZETA', 'zeta_good' in globals(), zeta_good('k99') if 'zeta_good' in globals() else None)\n"
            "print('BAD', 'bad_compiled' in globals())\n"
            "</python>"
        )
        status, records, manifest, outputs = self._run_once([probe, "<finish>done</finish>"])
        self.assertEqual(status, "finished", records[-6:])
        self.assertIn("HAND True 7", outputs[0])
        self.assertIn("ALPHA True 21", outputs[0])
        self.assertIn("ZETA True ['99']", outputs[0])
        self.assertIn("BAD False", outputs[0])

        # Verify diagnostic trace events name the skipped skill and reason
        skipped_events = [
            r for r in records if r["event"] == "library" and r.get("action") == "startup_entry_skipped"
        ]
        self.assertEqual(len(skipped_events), 1)
        self.assertEqual(skipped_events[0]["key"], "skills/bad_compiled.py")
        self.assertIn("re.compile", skipped_events[0]["error"])

        isolated_events = [
            r for r in records if r["event"] == "library" and r.get("action") == "startup_isolated"
        ]
        self.assertEqual(len(isolated_events), 1)
        self.assertEqual(
            isolated_events[0]["loaded"],
            ["skills/alpha_good.py", "skills/hand_add.py", "skills/zeta_good.py"],
        )
        self.assertEqual([e["key"] for e in isolated_events[0]["skipped"]], ["skills/bad_compiled.py"])

        # Verify manifest records active_library and skipped_library accurately
        cfg_snap = manifest["config"]
        self.assertEqual(
            sorted(cfg_snap["active_library"].keys()),
            ["skills/alpha_good.py", "skills/hand_add.py", "skills/zeta_good.py"],
        )
        self.assertEqual([e["key"] for e in cfg_snap.get("skipped_library") or ()], ["skills/bad_compiled.py"])

    def test_startup_isolates_single_broken_learned_skill_cleanly(self):
        learner = Learner(self.library, {"learn": "on"}, create=True)
        self._admit_direct(
            learner,
            "only_bad",
            "import re\nPAT = re.compile(r'a')\ndef only_bad(s):\n    return PAT.findall(s)\n",
            "assert only_bad('aa') == ['a', 'a']\n",
            origin="model",
        )
        probe = (
            "<python>\n"
            "until(None)\n"
            "expect('nothing', lambda: True)\n"
            "print('ONLY_BAD', 'only_bad' in globals())\n"
            "</python>"
        )
        status, records, manifest, outputs = self._run_once([probe, "<finish>done</finish>"])
        self.assertEqual(status, "finished", records[-6:])
        self.assertIn("ONLY_BAD False", outputs[0])
        skipped_events = [
            r for r in records if r["event"] == "library" and r.get("action") == "startup_entry_skipped"
        ]
        self.assertEqual(len(skipped_events), 1)
        self.assertEqual(skipped_events[0]["key"], "skills/only_bad.py")
        self.assertEqual([e["key"] for e in manifest["config"].get("skipped_library") or ()], ["skills/only_bad.py"])


class ReviewAndDreamingMemoryLimitHygieneTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._env = mock.patch.dict(
            os.environ,
            {
                "HARNESS_DATA": str(self.root / "data"),
                "HARNESS_HOME": str(self.root / "home"),
            },
        )
        self._env.start()
        self.identity = Identity("neon")
        self.life = Life(self.identity, orient_on_start=False)

    def tearDown(self):
        self.life.close()
        self._env.stop()
        self._tmp.cleanup()

    def test_quiet_review_and_dreaming_prompts_enforce_2000_char_retry_and_split_hygiene(self):
        # Seed a single near-limit scoped memory (>= 1600 chars)
        near_limit_text = "x" * NEAR_LIMIT_SCOPED_CHARS
        self.identity.remember(
            "near_limit_rules",
            near_limit_text,
            source="test",
            expected=self.identity.memory()["revision"],
            scope="scoped",
        )

        # 1. Inspect ACP quiet_learning_review wake event
        seen_review = []
        fake_session = mock.Mock()
        fake_session.wake = lambda why, events, **kw: seen_review.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_session):
            self.life._run(MAIN, Job("wake", MAIN, why=["quiet learning review"], whose="own", review_only=True))
        self.assertEqual(len(seen_review), 1)
        rev_data = seen_review[0]["data"]
        rev_instr = rev_data["instructions"]
        self.assertIn("2,000-character", rev_instr)
        self.assertIn("NEVER ignore the error", rev_instr)
        self.assertIn("retry until the write succeeds", rev_instr)
        scoped_row = next(m for m in rev_data["scoped_memories"] if m["key"] == "near_limit_rules")
        self.assertEqual(scoped_row["chars"], NEAR_LIMIT_SCOPED_CHARS)

        # 2. Inspect ACP quiet_dreaming_consolidation trigger + wake event
        scheduled = []
        with mock.patch.object(self.life.learning, "_uses_acp_backend", return_value=True), \
             mock.patch.object(self.life, "submit_quiet_dream", side_effect=lambda **kw: scheduled.append(kw) or True):
            res = self.life.learning.dream()
        self.assertTrue(res.get("acp_dream_scheduled"))
        self.assertEqual(len(scheduled), 1)
        dream_scoped = scheduled[0]["scoped_memories"]
        self.assertEqual(dream_scoped[0]["key"], "near_limit_rules")
        self.assertEqual(dream_scoped[0]["chars"], NEAR_LIMIT_SCOPED_CHARS)

        seen_dream = []
        fake_dream_sess = mock.Mock()
        fake_dream_sess.wake = lambda why, events, **kw: seen_dream.extend(events)
        with mock.patch.object(self.life, "_session", return_value=fake_dream_sess):
            self.life._run(
                MAIN,
                Job(
                    "wake",
                    MAIN,
                    why=["quiet dreaming consolidation"],
                    whose="own",
                    review_only=True,
                    dream_only=True,
                    scoped_memories=dream_scoped,
                ),
            )
        self.assertEqual(len(seen_dream), 1)
        dream_instr = seen_dream[0]["data"]["instructions"]
        self.assertIn("1600", dream_instr)
        self.assertIn("2,000-character", dream_instr)
        self.assertIn("NEVER ignore the error", dream_instr)
        self.assertIn("retry until the write succeeds", dream_instr)

        # 3. HTTP REVIEW & TOPOLOGY_CONSOLIDATE prompts include matching hygiene
        self.assertIn("2,000-character", REVIEW)
        self.assertIn("1600", TOPOLOGY_CONSOLIDATE)
        self.assertIn("2,000-character", TOPOLOGY_CONSOLIDATE)


if __name__ == "__main__":
    unittest.main()
