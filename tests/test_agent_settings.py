"""What the pages read and write besides the chats: usage over a stretch of days, the calendar's
entries changed and put back, the settings an identity has of its own (one name everywhere,
section.key), each setting described for a person in two languages, and a node of the tree
named by its path."""
from datetime import date, timedelta
import json
import time
from unittest import mock

import helpers  # noqa: F401  (source paths)

from harness import settings
from harness.problems import Problem
from harness.spending import Account

from test_agent_frontends import Base, run


class UsageTests(Base):
    def ledger(self, identity):
        """Calls of three kinds over three days: priced, under a plan, without a price."""
        folder = identity.directory / "usage"
        folder.mkdir(parents=True, exist_ok=True)
        today = date.today()
        rows = {0: [{"cost_usd": 0.02, "priced": True, "basis": "reported", "model": "a/b", "seconds": 1.5,
                     "source": {"kind": "chat", "id": "main", "whose": "owner"}},
                    {"cost_usd": 0.0, "priced": False, "basis": "plan", "plan_usd": 0.4, "model": "default",
                     "source": {"kind": "chat", "id": "main", "whose": "owner"}},
                    {"cost_usd": 0.01, "priced": True, "basis": "reported", "model": "a/b",
                     "source": {"kind": "task", "id": "run-7", "title": "sort the photos"}}],
                2: [{"cost_usd": 0.0, "priced": False, "basis": "local", "model": "llama",
                     "source": {"kind": "learning", "id": "chat-1", "whose": "own"}}],
                9: [{"cost_usd": 0.5, "priced": True, "basis": "estimated", "model": "a/b",
                     "source": {"kind": "chat", "id": "gone-chat"}}]}
        for back, calls in rows.items():
            day = (today - timedelta(days=back)).isoformat()
            (folder / f"{day}.jsonl").write_text("".join(json.dumps({"time": time.time() - back * 86400, **call}) + "\n"
                                                         for call in calls), encoding="utf-8")

    def test_a_stretch_is_split_by_day_by_conversation_and_by_what_else_it_was_for(self):
        from harness.sdk import Agent

        life = self.life()
        self.ledger(life.identity)
        kept = life.identity.directory / "sessions" / "chat-1" / "meta.json"  # of an earlier version
        kept.parent.mkdir(parents=True)
        kept.write_text(json.dumps({"title": "Photos"}), encoding="utf-8")
        week = Agent().usage("week")
        self.assertEqual((week["range"], week["cost_usd"], week["plan_usd"]), ("week", 0.03, 0.4))
        self.assertEqual(week["calls"], {"total": 4, "priced": 2, "plan": 1, "unpriced": 1})
        self.assertEqual((len(week["days"]), week["days"][-1]["calls"], week["days"][-1]["plan_calls"],
                          week["days"][-3]["unpriced_calls"], week["days"][0]["calls"]), (7, 3, 1, 1, 0))
        self.assertEqual([(row["chat"], row["title"], row["calls"], row["plan_usd"]) for row in week["by_chat"]],
                         [("main", "main", 2, 0.4)])
        self.assertEqual([(row["kind"], row["title"], row["cost_usd"]) for row in week["by_task"]],
                         [("task", "sort the photos", 0.01), ("learning", "Photos", 0.0)])
        self.assertEqual(week["quota"], {"limit": None, "left": 100, "next": None})
        # The month reaches the older day; a chat that is gone is said to be.
        month = Agent().usage("month")
        self.assertEqual((month["calls"]["total"], round(month["cost_usd"], 2), len(month["days"])), (5, 0.53, 30))
        self.assertEqual([(row["chat"], row["there"]) for row in month["by_chat"]], [("gone-chat", False), ("main", True)])
        self.assertEqual(Agent().usage()["calls"]["total"], 3)
        self.assertEqual(self.host.get("/api/agent/usage?identity=default&range=week")["cost_usd"], 0.03)

    def test_nothing_spent_is_empty_lists_and_a_wrong_range_says_which_there_are(self):
        account = Account(self.folder.name + "/none")
        found = account.span("month")
        self.assertEqual((found["calls"]["total"], found["days"], found["by_source"], found["by_model"]), (0, [], [], []))
        with self.assertRaisesRegex(ValueError, "today, week, month"):
            account.span("year")
        with self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
            account.span(start="yesterday")


class CalendarTests(Base):
    def test_an_entry_is_changed_removed_and_put_back(self):
        from harness.sdk import Agent
        from harness_agent.frontends import calendar_main

        life = self.life()
        agent = Agent()
        added = agent.calendar_add("Call Lin", "2030-03-04T15:00", until="2030-03-04T15:30")
        entry = added["result"]["id"]
        # Dragged to another day and made longer; its title and kind edited.
        changed = agent.calendar_update(entry, at="2030-03-05T10:00", until="2030-03-05T11:30", title="Call Lin and Bo",
                                        kind="goal")["result"]
        self.assertEqual((changed["title"], changed["kind"], changed["until"] - changed["at"]),
                         ("Call Lin and Bo", "goal", 5400))
        shown = agent.calendar("2030-03-05T00:00", "2030-03-06T00:00")["entries"]
        self.assertEqual([(row["id"], row["end"] - row["start"], row["has_end"]) for row in shown], [(entry, 5400, True)])
        # A change that does not check changes nothing.
        with self.assertRaises(Problem) as refused:
            agent.calendar_update(entry, title="Half applied", until="2030-03-05T09:00")
        self.assertEqual(refused.exception.code, "calendar_time")
        self.assertEqual(life.calendar.find(entry)["title"], "Call Lin and Bo")
        self.assertEqual(agent.calendar_update(entry, until=None)["result"]["until"], None)
        agent.calendar_remove(entry)
        self.assertEqual(agent.calendar("2030-03-05T00:00", "2030-03-06T00:00")["entries"], [])
        back = agent.calendar_restore()["result"]
        self.assertEqual(back["title"], "Call Lin and Bo")
        entry = back["id"]
        with self.assertRaises(Problem) as nothing:
            agent.calendar_restore()
        self.assertEqual(nothing.exception.code, "calendar_gone")
        status, out, err = run(calendar_main, "update", entry, "--title", "Call everyone", "--at", "2030-03-06T09:00")
        self.assertEqual(status, 0, err)
        self.assertIn("Call everyone", out)
        status, out, _ = run(calendar_main, "remove", entry)
        status, out, _ = run(calendar_main, "restore", entry)
        self.assertIn("back on the calendar: Call everyone", out)

class TakeTests(Base):
    def test_a_backup_sent_as_a_file_is_restored_and_a_refusal_says_what_to_do(self):
        import base64

        from harness_agent.identity import take
        from harness_agent.memory import state

        life = self.life()
        other = state.create("travel", display="Travel")
        folder = __import__("pathlib").Path(self.folder.name)
        take.backup(other, folder / "travel.harness-backup", "correct horse")
        blob = base64.b64encode((folder / "travel.harness-backup").read_bytes()).decode()

        def restore(**more):
            return self.host.post("/api/agent/take", {"action": "restore", "name": "travel.harness-backup", "data": blob,
                                                      "passphrase": "correct horse", **more})

        for more, code in (({}, "identity_exists"), ({"passphrase": "wrong", "replace": True}, "backup_passphrase"),
                           ({"data": base64.b64encode(b"some text").decode()}, "not_backup"), ({"data": "%%"}, "backup_data")):
            with self.assertRaises(Problem) as refused:
                restore(**more)
            self.assertEqual(refused.exception.code, code, more)
            self.assertTrue(refused.exception.fix)
        self.assertTrue((other.directory / "identity.json").is_file())   # a refusal touched nothing
        state.delete("travel")
        done = restore()
        self.assertEqual((done["identity"], done["name"]), ("travel", "Travel"))
        self.assertIn("travel", state.identities())
        # The limit is a number of dollars or none, and the quota can be filled up.
        for limit in (0, 5000, "2", True):
            with self.assertRaises(Problem) as refused:
                self.host.post("/api/agent/usage", {"identity": "default", "limit": limit})
            self.assertEqual(refused.exception.code, "quota_limit")
        self.assertEqual(self.host.post("/api/agent/usage", {"identity": "default", "limit": 2})["quota"]["limit"], 2.0)
        self.assertEqual(self.host.post("/api/agent/usage", {"identity": "default", "fill": True})["quota"]["left"], 100)
        self.assertIsNone(self.host.post("/api/agent/usage", {"identity": "default", "limit": None})["quota"]["limit"])


class SettingTests(Base):
    def post(self, **body):
        return self.host.post("/api/agent/settings", {"identity": "default", **body})

    def test_a_work_directory_is_chosen_when_an_agent_is_created_and_no_folder_with_files_can_be(self):
        import contextlib
        import io
        from pathlib import Path

        from harness.cli import _config
        from harness.sdk import Agent
        from harness_agent import cli
        from harness_agent.memory import state

        life = self.life()
        mock.patch("harness.host.Host.connect", lambda **_: self.host).start()  # the command line asks this one, and starts none
        root = Path(self.folder.name).resolve()
        owners = root / "owners"
        (owners / "src").mkdir(parents=True)
        (owners / "owner.txt").write_bytes(b"mine")
        name, directory = life.identity.name, life.identity.world_directory

        def new(folder):
            with contextlib.redirect_stdout(io.StringIO()):
                cli.main(["new", "scout", "--work-directory", str(folder)])

        for ask in (lambda: self.host.post("/api/agent/identity", {"action": "new", "id": "scout", "name": "Scout", "work_directory": str(owners)}),
                    lambda: self.host.post("/api/agent/identity", {"action": "setup", "id": "default", "name": "Changed", "work_directory": str(owners)}),
                    lambda: self.host.post("/api/agent/identity", {"action": "setup", "id": "default", "new_id": "scout", "work_directory": str(owners)}),
                    lambda: Agent.new("scout", work_directory=str(owners)), lambda: new(owners)):
            with self.assertRaises((Problem, state.WorkspaceError)) as refused:
                ask()
            self.assertIn("is not empty", str(refused.exception))
            self.assertIn("Terminal", refused.exception.fix)
        self.assertEqual((state.identities(), life.identity.name, life.identity.own()), (["default"], name, {}))
        self.assertEqual({file.relative_to(owners).as_posix(): file.is_file() and file.read_bytes() for file in owners.rglob("*")}, {"owner.txt": b"mine", "src": False})
        # Afterwards it cannot be chosen: there is no such setting.
        for ask in (lambda: self.post(key="agent.workspace_path", value=str(root / "empty")),
                    lambda: _config(["set", "agent.workspace_path", str(root / "empty"), "--identity", "default"])):
            with self.assertRaises((Problem, ValueError)) as refused:
                ask()
            self.assertIn("workspace_path", str(refused.exception))
        self.assertEqual((life.identity.world_directory, (root / "empty").exists()), (directory, False))
        # An empty one can be, by each of the three.
        for number, ask in enumerate((new, lambda folder: Agent.new("scout", work_directory=folder), lambda folder: self.host.post(
                "/api/agent/identity", {"action": "new", "id": "scout", "work_directory": str(folder)}))):
            folder = root / f"chosen{number}"
            ask(folder)
            self.assertEqual((state.Identity("scout", create=False).world_directory, [one.name for one in folder.iterdir()]), (folder, [state.STORAGE]))
            self.host.post("/api/agent/identity", {"action": "delete", "id": "scout"})
            self.assertEqual(list(folder.iterdir()), [])

    def test_an_identitys_own_value_has_one_name_however_a_frontend_writes_it(self):
        from harness.paths import data
        from harness.sdk import Agent

        life = self.life()
        # The whole name as the key; the section and the key; and the section given twice.
        self.assertEqual(self.post(key="agent.wakes_at_once", value=2)["own"], {"agent.wakes_at_once": 2})
        self.post(section="agent", key="reasoning_effort", value="default")
        found = self.post(section="agent", key="agent.model_options", value={"thinking": "on"})
        self.assertEqual(found["own"], {"agent.wakes_at_once": 2, "agent.reasoning_effort": "default", "agent.model_options": {"thinking": "on"}})
        self.assertEqual(found["values"]["agent.reasoning_effort"], "default")
        self.assertEqual(settings.Settings(data()).get()["agent"]["reasoning_effort"], "")   # the global one is untouched
        self.assertEqual(life.identity.settings()["reasoning_effort"], "default")
        # null: the global value again. Python reads and writes the same.
        self.assertNotIn("agent.wakes_at_once", self.post(key="agent.wakes_at_once", value=None)["own"])
        self.assertEqual(Agent().set("agent.reasoning_effort", "default")["values"]["agent.reasoning_effort"], "default")
        self.assertEqual(Agent().settings()["own"]["agent.reasoning_effort"], "default")
        # A switch for the web that an earlier version kept holds, with the names it had besides.
        self.assertTrue(life.identity.allows("web_search"))
        kept = self.post(key="access.capabilities", value={"web_search": False, "desktop": True})["own"]["access.capabilities"]
        self.assertEqual(kept, {"web_search": False, "browser": True, "desktop": True})
        self.assertEqual((life.identity.allows("web_search"), life.identity.allows("browser")), (False, True))
        for body, code in ((dict(key="general.theme", value="dark"), "global_setting"),
                           (dict(key="agent.reasoning_effort", value="sometimes"), "setting_value"),
                           (dict(key="agent.nothing", value=1), "no_setting"), (dict(key="budget", value=1), "no_setting"),
                           (dict(key="agent.proactive", value="on"), "no_setting"), (dict(key="learning.mode", value="off"), "global_setting")):
            with self.assertRaises(Problem) as refused:
                self.post(**body)
            self.assertEqual(refused.exception.code, code, body)

    def test_reading_one_setting_by_its_name_leaves_the_identitys_own_value(self):
        life = self.life()
        self.post(key="agent.wakes_at_once", value=12)
        # A GET that names a setting has no value to give: it reads, as the one without the name does.
        found = self.host.get("/api/agent/settings?identity=default&key=agent.wakes_at_once")
        self.assertEqual((found["own"], found["values"]["agent.wakes_at_once"]), ({"agent.wakes_at_once": 12}, 12))
        self.assertEqual(life.identity.own(), {"agent.wakes_at_once": 12})
        # Nor does a GET that gives a value write it.
        found = self.host.get("/api/agent/settings?identity=default&key=agent.wakes_at_once&value=2")
        self.assertEqual((found["own"], life.identity.own()), ({"agent.wakes_at_once": 12}, {"agent.wakes_at_once": 12}))
        # null is still how it gets the global value again.
        self.assertEqual(self.post(key="agent.wakes_at_once", value=None)["own"], {})

    def test_every_setting_is_described_for_a_person_in_two_languages(self):
        self.life()
        schema = self.host.get("/api/agent/settings?identity=default")["schema"]
        row = schema["agent.reasoning_effort"]
        self.assertEqual((row["title"], row["type"], row["scope"]), ({"en": "Reasoning effort", "zh": "默认思考强度"}, "choice", "identity"))
        self.assertEqual((row["labels"]["low"], row["options"][row["choices"].index("low")]), ({"en": "Low", "zh": "低"}, {"value": "low", "en": "Low", "zh": "低"}))
        self.assertEqual(row["about"], row["description"])
        described = settings.described()
        for section, keys in settings._CORE_SCHEMA.items():
            for key in keys:
                found = described[section][key]
                self.assertNotEqual(found["title"]["zh"], found["title"]["en"] if section != "general" else None,
                                    f"{section}.{key} has no Chinese title")
                if found["type"] == "choice":
                    self.assertEqual(found["choices"], list(keys[key].bounds))
                    self.assertTrue(all(found["labels"][value]["zh"] and found["labels"][value]["en"]
                                        for value in found["choices"]))
        # A setting of a package that says nothing more is called by its key, a choice by its value.
        plain = settings.describe("kit", "arm_speed", settings.Setting("fast", "choice", ("fast", "slow_start"), "how fast"))
        self.assertEqual((plain["title"]["en"], plain["labels"]["slow_start"], plain["about"]["zh"]),
                         ("Arm speed", {"en": "slow start", "zh": "slow start"}, "how fast"))
        with self.assertRaisesRegex(ValueError, r"did you mean learning.mode\?"):
            settings.split("learning.mod")

    def test_every_setting_of_every_package_here_has_its_words_in_both_languages(self):
        described = settings.described()
        self.assertGreater(len(described["computer"]), 15)
        for section, keys in described.items():
            for key, found in keys.items():
                name = f"{section}.{key}"
                self.assertTrue(settings.SCHEMA[section][key].title, f"{name} is called by its key only")
                self.assertTrue(found["title"]["zh"] and found["about"]["zh"], name)
                self.assertNotEqual(found["about"]["zh"], found["about"]["en"], f"{name} has no Chinese description")
                if found["type"] == "choice":
                    given = settings.SCHEMA[section][key].labels or {}
                    self.assertEqual(set(given), set(found["choices"]), f"{name}: a label for every choice")
        # What no frontend shows a person: keys that do nothing any more, or only carry what an
        # earlier version kept. Tuning few people need is marked, not hidden.
        hidden = sorted(f"{section}.{key}" for section, keys in described.items() for key, found in keys.items()
                        if not found["shown"])
        self.assertEqual(hidden, ["access.capabilities", "model.think_interval", "model.think_while_acting"])
        self.assertTrue(described["computer"]["vm_accel"]["advanced"])
        self.assertFalse(described["computer"]["mode"]["advanced"])
