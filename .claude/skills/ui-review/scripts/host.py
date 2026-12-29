"""Serve this checkout's app from a throwaway folder, filled with content that breaks layouts.

    python .claude/skills/ui-review/scripts/host.py [--port N] [--language zh|en] [--new]

No model is called and nothing of the user's is read: the folder is new and removed at the end. No external agent
is started or installed either: a stand-in that is not signed in has the name of each. With --new it is a computer
on which the app was never opened: no model, no agent, and an agent of OpenClaw to bring over.
"""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
LONG = "负责跨时区发布与回归验证以及所有人都不想接的那些事的伙伴"
SOLID = "bartholomew.fitzgerald@northwind-industries-holdings-international.example.com"
PEOPLE = [("j", "J"), ("long", LONG), ("solid", SOLID), ("markup", "<b>Bold</b> & **stars**"),
          ("emoji", "👩🏽‍💻 Priya"), ("accents", "Đặng Thị Ngọc Hân"), ("empty", "Nothing said yet"),
          *((f"p{n}", f"Partner {n}") for n in range(1, 9))]
SAID = ["好", "https://example.com/workspaces/acme/projects/q3-launch/docs/" + "9f8e7d6c5b4a" * 12,
        "**重点**：`cursor.next()`\n\n- 一\n- 二\n\n| 文件 | 改动 |\n|---|---|\n| " + "very_long_file_name_" * 5 + ".py | +1 −1 |",
        "<script>alert(1)</script> &amp; literal", "长段落" * 160,
        "```python\n" + "value = " + " + ".join(f"term_{n}" for n in range(60)) + "\n```", "👍"]


PERSONAS = {"long": "\n\n".join([SAID[4][:300], "- 一\n- 二", SAID[1], "<b>Dry</b> & short."]), "empty": ""}


def fill(server):
    import harness_agent.host as agent
    from harness_agent.app import exchanged
    from harness_agent.identity import presets

    presets.save_owner_profile("Alex")
    for name, title in PEOPLE:
        agent.identity_change(server, {"action": "new", "id": name, "name": title, "text": PERSONAS.get(name, title)})
    lives = server.background["agent"]
    person, now = {"platform": "harness", "account": "@user"}, time.time()
    for name, count in (("long", 600), ("solid", 14), ("markup", 14), ("j", 1)):
        messages = [{"sender": person if n % 2 else {"object": "/Agent"}, "content": {"text": SAID[n % len(SAID)]}, "time": now - (count - n) * 60,
                     "state": "received" if n % 2 else "sent"} for n in range(count)]
        for first in range(0, count, 100):
            lives.life(name).world_event(exchanged("chat", "kept", content={"conversations": [{"participant": person, "messages": messages[first:first + 100]}]}), wait=60)
    soon = (time.time() // 1800 + 1) * 1800
    for account, text, after in (("@user", SAID[0], 0), ("j", SAID[1], 1), ("solid", LONG * 2, 2), ("@user", "J", 26)):
        lives.exchange.event(account, "long", "calendar", "create", content={"text": text, "time": soon + after * 3600, "lasts": 3600})
    shared, works = lives.exchange.showcase, []
    for account, title, body, name in (("@user", "J", SAID[2], "j.md"), ("solid", SOLID * 2, SAID[4], "a" * 90 + ".txt"),
                                       ("j", "<b>Bold</b>", "<h1>hi</h1><script>document.body.append('script')</script>", "page.html"),
                                       ("accents", LONG * 2, '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 4"><circle cx="4" cy="2" r="2"/></svg>', "dot.svg")):
        kind = {"md": "markdown", "txt": "text", "svg": "image"}.get(name.rpartition(".")[2], "html")
        works.append(shared.publish(account, {"title": title, "kind": kind, "body": body, "name": name}))
    for n in range(30):
        shared.comment(("@user", "solid", "markup")[n % 3], works[-1], SAID[n % len(SAID)])
    shared.deliver(lives.life("long"))
    tasks = lives.exchange.event
    for n in range(40):
        tasks(("@user", "solid", "j")[n % 3], "long", "tasks", "create", content={"text": SAID[n % len(SAID)]})
    for account, number in (("j", 9), ("@user", 10), ("solid", 11)):
        tasks(account, "long", "tasks", "claim", object=f"/App/tasks/{number}")
    connected(lives.life("long"), exchanged)
    remembered(server, agent, lives.life("long"))
    spent(lives.life("long").identity.account())
    for room, title, members in (("two", "J", ["owner", "j"]), ("many", LONG * 2, ["owner", *(p for p, _ in PEOPLE)])):
        agent.commons(server, {"action": "create_room", "room": room, "title": title, "members": members})


def connected(life, exchanged):
    """Accounts on platforms, in every state, one with much said there and people who wait to be let in. Nothing is behind them."""
    things = {"things": {"chat": {"in": None}}, "messages": {"send": True, "reply": True, "private": "private:", "kind": "chat"},
              "programs": {"chat": {"react": {"verb": "x.react", "effect": "change", "about": "", "takes": {}}}, "": {"send_a_letter_to_an_address": {"verb": "x.letter", "effect": "send", "about": "", "takes": {"to": {"required": True, "about": "who"}}}}}}
    for name, title, state, reason, what in (("far", "Far", "connected", None, "telegram"), ("solid", SOLID, "not connected", "a participant has to give: " + SOLID, "telegram"), ("gone", LONG, "disconnected", None, "telegram"),
                                             ("notes", LONG, "connected", None, "mcp-notes"), ("files", "Files", "not connected", "a participant has to give: API_KEY", "mcp-files")):
        life.world_event(exchanged("App", "adopted", content={
            "name": name, "what": what, "title": title, "declared": things, "state": state, "reason": reason, "settings": {}, "account": SOLID, "connected_by": {"platform": "harness", "account": "@user"},
            "consenting": [{"platform": "harness", "account": "@user"}], "admission": {"people": "ask first", "groups": "ask first"},
            "admitted": {"people": ["lin", SOLID], "groups": [{"group": "group:tea"}, {"group": f"group:{LONG}", "hears": "addressed"}]}}), wait=60)
    for n, (account, name) in enumerate((("lin", "Lin"), ("kai", LONG), ("x", "<b>x</b>"), ("lin", "Lin"), ("kai", LONG), (SOLID, SOLID))):
        life.world_event(exchanged("far", "message", participant={"platform": "far", "account": account}, content={
            "in": [{"kind": "chat", "id": f"private:{account}", "name": name}], "person": {"platform": "far", "account": account}, "title": name, "message": {"text": SAID[n % len(SAID)], "entry": {"data": {"name": name}}}}), wait=60)


def remembered(server, agent, life):
    """What it wrote down, each in a wake of its own, as its model would."""
    from world_entries import StandIn, asked
    from harness_agent.agent.wake import Reply

    life.given_ask = model = StandIn(life)
    for text in ("主人叫 Alex，周五下午不开会。", SAID[4], SAID[1], "<b>Bold</b> & **stars**"):
        model.answer = lambda context, *_: Reply([asked("/Agent/memory", "create", text=text)] if all(one["from"] == "node" for one in context) else [])
        agent.api["say"](server, {"identity": life.identity.id, "text": text[:40]})
        until = time.time() + 30
        while time.time() < until and not life.world_gives("/Agent/memory", "find", kind="text", text=text)["records"]:
            time.sleep(0.1)
    life.given_ask = None


def spent(account):
    """Calls of every kind there is: paid, under a plan, on this computer, and of a price that nobody knows."""
    from types import SimpleNamespace as Chat

    paid, plan = Chat(model="vendor/" + "a-model-with-a-long-name-" * 3, base_url=None), Chat(model="default", plan=True, base_url=None)
    here, far = Chat(model="llama", base_url="http://127.0.0.1:1/v1"), Chat(model="far", base_url="https://api.example.com/v1")
    for chat, usage, times in ((paid, {"cost_usd": 0.0123, "seconds": 3}, 12), (plan, {"cost_usd": 0.4, "seconds": 9}, 1234), (here, {"seconds": 2}, 7), (far, {"seconds": 5}, 30)):
        for n in range(times):
            account.charge(chat, usage, {"kind": "chat", "id": "main"} if n % 2 else {"kind": "learning", "id": "x", "title": LONG})


def apart(folder):
    """External agents stay out of it, by the list that their package has of them. Codex finds the user's folder without HOME, so each is told its own.
    PATH has a stand-in of each program first and is not read from the system again, where the real ones are; nobody is asked whether they are signed in,
    and no adapter is installed."""
    from harness import onboarding, providers
    from harness.core import user_env
    from harness_external_agents import agents, host, registry

    def install(identifier):
        raise ValueError("nothing is installed here")

    registry.install = install
    onboarding.signed_in = lambda path, agent: False if agent.status else None
    programs = {agent.executable for agent in providers.AGENTS.values()} | {row["argv"][0] for row in host.TERMINALS.values()} \
        | {kind.program for kind in agents.ExternalAgent.__subclasses__()}
    for name in list(os.environ):
        if name.upper().startswith(tuple(f"{program.upper()}_" for program in programs)):
            del os.environ[name]
    own = ["APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"]
    for name in own + [f"{program.upper()}_{what}" for program in programs for what in ("HOME", "CONFIG_DIR")]:
        os.environ[name] = str(Path(folder, "user", name))
        Path(os.environ[name]).mkdir(parents=True)
    stand_ins = Path(folder, "bin")
    stand_ins.mkdir()
    for program in programs:
        path = stand_ins / (f"{program}.cmd" if os.name == "nt" else program)
        path.write_text("@exit /b 1\n" if os.name == "nt" else "#!/bin/sh\nexit 1\n")
        path.chmod(0o755)
    os.environ["PATH"] = os.pathsep.join([str(stand_ins), os.environ["PATH"]])
    user_env.refresh_user_path = lambda *_, **__: os.environ["PATH"]
    user_env.hydrate_user_env = lambda **_: {}


def main():
    options = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    options.add_argument("--port", type=int, default=0)
    options.add_argument("--language", choices=("zh", "en"), default="zh")
    options.add_argument("--new", action="store_true")
    chosen = options.parse_args()
    with tempfile.TemporaryDirectory(prefix="ui-review-", ignore_cleanup_errors=True) as folder:
        for name in list(os.environ):
            if name.startswith("HARNESS_") or name.endswith(("_API_KEY", "_TOKEN")):
                del os.environ[name]
        os.environ.update(HARNESS_HOME=f"{folder}/home", HARNESS_DATA=f"{folder}/data", HOME=folder, USERPROFILE=folder)
        sys.path[:0] = [str(ROOT / "src"), *(str(p) for p in (ROOT / "packages").iterdir() if p.is_dir()), str(ROOT / "tests")]
        apart(folder)

        import harness
        from harness.host import login
        from harness.host.server import HostServer, TaskHost, free_port, mark_data
        from harness.paths import data
        from harness.settings import Settings, change
        from harness.spending import SpendingLimit
        from harness_agent.runtime.life import Life

        # The partners stay still: no model is asked. Nothing here has to survive a power cut either.
        def no_model(self, context, *, on_begin, call):
            if self.given_ask is not None:
                return self.given_ask(context, on_begin=on_begin, call=call)
            raise SpendingLimit("no model is asked here")

        Life._ask = no_model
        os.fsync = lambda fd: None
        login.install = login.uninstall = lambda: {}  # what starts with this computer is the user's
        data().mkdir(parents=True)
        Settings(data()).update({"general": {"language": chosen.language}})
        if chosen.new:
            openclaw = Path(folder, ".openclaw", "workspace")
            openclaw.mkdir(parents=True)
            (openclaw / "SOUL.md").write_text("Dry.", encoding="utf-8")
            (openclaw / "IDENTITY.md").write_text("- **Name:** Clawd\n", encoding="utf-8")
        else:
            model = {"provider": "acp:claude-acp", "model": "default"}
            (data() / "models.json").write_text(json.dumps([{**model, "base_url": None, "name": "Claude Code", "enabled": True}]))
            (data() / "onboarded.json").write_text(json.dumps({"at": time.time(), "version": harness.__version__}))
            change(data(), lambda s: s.setdefault("model", {}).update(model))
        app = TaskHost(data())
        mark_data(app.directory)
        with HostServer(("127.0.0.1", chosen.port or free_port()), app, token="ui-review", idle=10**9) as server:
            server.start_background()
            if not chosen.new:
                fill(server)
            print(f"data in {folder}")
            print(f"http://127.0.0.1:{server.server_address[1]}/?token=ui-review", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
