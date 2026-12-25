"""What the pages read and write besides the chats: usage over a stretch of days, the calendar's
entries changed and put back, the settings an identity has of its own (one name everywhere,
section.key), each setting described for a person in two languages, and a node of the tree
named by its path."""
from datetime import date, timedelta
import json
import time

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
                     "source": {"kind": "learning", "id": "main", "whose": "own"}}],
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
        week = Agent().usage("week")
        self.assertEqual((week["range"], week["cost_usd"], week["plan_usd"]), ("week", 0.03, 0.4))
        self.assertEqual(week["calls"], {"total": 4, "priced": 2, "plan": 1, "unpriced": 1})
        self.assertEqual((len(week["days"]), week["days"][-1]["calls"], week["days"][-1]["plan_calls"],
                          week["days"][-3]["unpriced_calls"], week["days"][0]["calls"]), (7, 3, 1, 1, 0))
        self.assertEqual([(row["chat"], row["title"], row["calls"], row["plan_usd"]) for row in week["by_chat"]],
                         [("main", "Main conversation", 2, 0.4)])
        self.assertEqual([(row["kind"], row["title"], row["cost_usd"]) for row in week["by_task"]],
                         [("task", "sort the photos", 0.01), ("learning", "Main conversation", 0.0)])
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

    def test_an_identitys_own_value_has_one_name_however_a_frontend_writes_it(self):
        from harness.paths import data
        from harness.sdk import Agent

        life = self.life()
        # The whole name as the key; the section and the key; and the section given twice
        # (what the page sent, which used to end as "no setting agent.agent.stale_hours"
        # and then change the global value).
        self.assertEqual(self.post(key="agent.stale_hours", value=3.5)["own"], {"agent.stale_hours": 3.5})
        self.post(section="agent", key="keep_days", value=9)
        found = self.post(section="agent", key="agent.proactive", value="learn_only")
        self.assertEqual(found["own"], {"agent.stale_hours": 3.5, "agent.keep_days": 9, "agent.proactive": "learn_only"})
        self.assertEqual(found["values"]["agent.stale_hours"], 3.5)
        self.assertEqual(settings.Settings(data()).get()["agent"]["stale_hours"], 0.0)   # the global one is untouched
        self.assertEqual(life.identity.settings()["stale_hours"], 3.5)
        self.assertEqual(self.post(key="learning.mode", value="review_first")["values"]["learning.mode"], "review_first")
        self.assertEqual(self.post(key="learning.admission", value="by_environment")["own"]["learning.admission"],
                         "by_environment")
        # null: the global value again. Python reads and writes the same.
        self.assertNotIn("agent.stale_hours", self.post(key="agent.stale_hours", value=None)["own"])
        self.assertEqual(Agent().set("agent.keep_days", 30)["values"]["agent.keep_days"], 30)
        self.assertEqual(Agent().settings()["own"]["agent.keep_days"], 30)
        for body, code in ((dict(key="general.theme", value="dark"), "global_setting"),
                           (dict(key="agent.proactive", value="sometimes"), "setting_value"),
                           (dict(key="agent.nothing", value=1), "no_setting"), (dict(key="budget", value=1), "no_setting"),
                           (dict(key="spaces.nowhere.proactive", value="do"), "no_place")):
            with self.assertRaises(Problem) as refused:
                self.post(**body)
            self.assertEqual(refused.exception.code, code, body)

    def test_every_setting_is_described_for_a_person_in_two_languages(self):
        self.life()
        schema = self.host.get("/api/agent/settings?identity=default")["schema"]
        row = schema["agent.proactive"]
        self.assertEqual((row["title"], row["type"], row["scope"]), ({"en": "Autonomous mode", "zh": "自主运行模式"},
                                                                    "choice", "identity"))
        self.assertEqual((row["choices"], row["labels"]["learn_only"], row["options"][1]),
                         (["on", "learn_only", "off"], {"en": "Only to learn", "zh": "只为学习"},
                          {"value": "learn_only", "en": "Only to learn", "zh": "只为学习"}))
        self.assertTrue(row["about"]["zh"].startswith("on："))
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
        self.assertEqual(hidden, ["model.think_interval", "model.think_while_acting", "personal.about",
                                  "personal.instructions"])
        self.assertTrue(described["computer"]["vm_accel"]["advanced"])
        self.assertFalse(described["computer"]["mode"]["advanced"])
