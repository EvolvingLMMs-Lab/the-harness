"""The app with the film's story in it: this checkout's own session host, with data of its own and no model.

    python host.py <zh|en> <folder> <port>      prints "ready" once the day is in; once <folder>/night
                                                exists it has the night pass and prints "morning"

Everything the film shows is rendered by the app itself from what this writes (capture.mjs takes the pages)."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

LANG, FOLDER, PORT = sys.argv[1], Path(sys.argv[2]).resolve(), int(sys.argv[3])
for name in list(os.environ):
    if name.endswith(("_API_KEY", "_TOKEN")) or name.startswith("HARNESS_"):
        os.environ.pop(name)
os.environ.update(HARNESS_HOME=str(FOLDER / "home"), HARNESS_DATA=str(FOLDER / "data"))
sys.path[:0] = [str(Path(__file__).resolve().parents[3] / folder) for folder in ("src", "tests")]

import harness  # noqa: E402
from harness.host.server import HostServer, TaskHost, mark_data  # noqa: E402
from harness.paths import data  # noqa: E402
from harness.sdk import approval  # noqa: E402
from harness.settings import Settings, change  # noqa: E402
import harness_agent.places.chats as chats_module  # noqa: E402
import harness_agent.runtime.life as life_module  # noqa: E402
from world_entries import add  # noqa: E402


def L(en, zh):
    return zh if LANG == "zh" else en


def project() -> Path:
    """tinyq, an open-source project whose CI fails now and then."""
    repo = FOLDER / "tinyq"
    files = {
        "tinyq/server.py": "import socket\n\n\nclass Server:\n    def __init__(self, port):\n        self.socket = socket.create_server((\"127.0.0.1\", port))\n\n"
                           "    def ready(self):\n        return self.socket.getsockname()[1] > 0\n",
        "tests/test_server.py": "from tinyq.server import Server\n\n\ndef test_server_starts():\n    server = Server(port=8080)\n    assert server.ready()\n",
    }
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=Lin", "-c", "user.email=lin@tinyq.dev"]
    for words in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "Start the server"]):
        subprocess.run([*git, *words], check=True)
    return repo


def stand_in_for_gh() -> None:
    """A `gh` that answers without reaching GitHub: what the agent learns here really runs."""
    folder = FOLDER / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "gh.cmd").write_text('@echo off\r\nif "%2"=="list" echo [{"databaseId": 18420}]\r\n', encoding="utf-8")
    (folder / "gh").write_text('#!/bin/sh\n[ "$2" = list ] && echo \'[{"databaseId": 18420}]\'\nexit 0\n', encoding="utf-8")
    (folder / "gh").chmod(0o755)
    os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]
    assert Path(shutil.which("gh")).parent == folder


class Clock:
    """The chats' `time`, at the hour the story is at."""

    now = time.time()

    def time(self):
        Clock.now += 0.4
        return Clock.now

    def __getattr__(self, name):
        return getattr(time, name)


FAILED = """FAILED tests/test_server.py::test_server_starts
OSError: [Errno 98] Address already in use
1 failed, 127 passed in 2.31s"""
PASSED = "." * 72 + " [ 56%]\n" + "." * 56 + " [100%]\n128 passed in 2.18s"
DIFF = """@@ -4,3 +4,3 @@
 def test_server_starts():
-    server = Server(port=8080)
+    server = Server(port=0)
     assert server.ready()
"""
SKILL = {
    "name": "rerun_flaky_ci",
    "code": """import json, shutil, subprocess


def gh(*words):
    gh = [shutil.which("gh"), "run", *words]
    done = subprocess.run(gh, capture_output=True, text=True)
    return json.loads(done.stdout or "null")


def rerun_flaky_ci(repo):
    last = gh("list", "-R", repo, "-s", "failure", "--json", "databaseId")[0]
    run = str(last["databaseId"])
    gh("rerun", run, "-R", repo, "--failed")
    return {"rerun": run}
""",
    "test": """import skill
calls = []
skill.gh = lambda *words: calls.append(words) or [{"databaseId": 7}]
assert skill.rerun_flaky_ci("lin/tinyq") == {"rerun": "7"}
assert calls[1][:2] == ("rerun", "7")
""",
}
NIGHT = 14   # how often CI fails while its owner sleeps
woken = []   # the times a model would have been called


def at(hour, minute=0, day=0):
    return datetime.datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp() + day * 86400


def ci_failed(life, number, repo="lin/tinyq"):
    """What the GitHub channel tells the agent when a run fails (packages/github)."""
    title = "CI workflow run failed for main branch"
    LIVE["event"](life, "github", {
        "id": f"gh{number}", "seq": 1000 + number, "type": "github.notification", "source": "outside", "time": Clock.now,
        "data": {"chat": f"repo:{repo}", "repo": repo, "kind": "CheckSuite", "reason": "ci_activity", "title": title,
                 "url": f"https://github.com/{repo}", "failed": True, "text": f"CheckSuite in {repo} (ci_activity): {title}",
                 "message": f"gh{number}", "group_name": repo, "addressed": True, "named": False, "owner": False}})


LIVE = {}


def story(life, repo):
    """The day, until it has grown the reaction."""
    chats, clock = life.chats, Clock
    chats_module.time = Clock()

    def step(chat, skill, label, args, result, ok=True, seconds=0.6):
        chats.record(chat, "task_step", kind="skill", skill=skill, label=label, ok=ok, seconds=seconds, args=args, result=result)

    life.identity.rename("Ghost Bot")
    life.identity.set_avatar_preset("ghost-cyan")
    place = life.project(str(repo))
    # Nothing reacts to what is written here; what does react is called by name (ci_failed).
    LIVE["event"] = life_module.Life._event
    life_module.Life._event = life_module.Life._tick = life_module.Life._handle_feed_items = lambda self, *given: None
    life_module.Life.wake = lambda self, chat, why, **more: woken.append(why)

    # It speaks first.
    clock.now = at(8, 30)
    chats.record("main", "reply", text=L("Hi, I'm Ghost Bot. What should I call you?", "你好，我是 Ghost Bot。平时怎么称呼你？"))
    chats.record("main", "reply", text=L("CI is red on `tinyq`. I'll take a look.", "`tinyq` 的 CI 挂了，我去看看。"))

    # It goes and fixes it, and asks before it publishes as its owner. The second chat is the same one after the answer.
    work = f"place-{place['id']}"
    shown = approval.present({"what": "uv publish", "verb": "publish", "effect": "publish", "target": "tinyq 0.4.1"})
    card = {"code": "A7", "what": shown["what"], "title": shown["title"], "target": "tinyq 0.4.1", "verb": shown["verb"],
            "effect": shown["effect"], "effect_label": shown["effect_label"], "authority": "own",
            "detail": {L("Command", "命令"): "uv publish", L("To", "发布到"): "PyPI"}}
    for chat, state in ((work, "waiting"), ("answered", "approved")):
        clock.now = at(11, 30)
        chats.ensure(chat, kind="place" if chat == work else "new", title="tinyq", place=place["id"])
        chats.record(chat, "action", verb="task", goal=L("Get CI green again", "让 CI 变绿"), run="r1")
        step(chat, "run", "Run pytest -q", {"command": "pytest -q"}, {"exit_code": 1, "output": FAILED}, ok=False, seconds=2.3)
        step(chat, "edit", "Edit tests/test_server.py", {"path": "tests/test_server.py"}, {"added": 1, "removed": 1, "diff": DIFF})
        step(chat, "run", "Run pytest -q", {"command": "pytest -q"}, {"exit_code": 0, "output": PASSED}, seconds=2.2)
        chats.record(chat, "outcome", verb="task", run="r1", end="done")
        chats.record(chat, "reply", text=L("Fixed, all 128 tests pass. 0.4.1 is ready to publish.", "修好了，128 个测试全过。0.4.1 可以发布了。"))
        chats.record(chat, "approval", **card, state=state)
    for hidden in ("answered", "plans"):
        chats.ensure(hidden, kind="new", title=hidden)
        chats.archive(hidden)
    source = repo / "tests" / "test_server.py"
    source.write_text(source.read_text(encoding="utf-8").replace("port=8080", "port=0"), encoding="utf-8")

    # It puts its own plans between its owner's.
    kept, clock.now = clock.now, at(7)
    for title, start, by in ((L("Team sync", "周会"), 16, "owner"), (L("Go through open issues", "整理没处理的 issue"), 17, "agent"),
                             (L("Dinner with Mia", "和小米吃饭"), 19, "owner"), (L("Learn to handle flaky CI", "学会处理偶发的 CI 失败"), 20, "agent")):
        add(life, title, at(start), until=at(start + 1), by=by)
    clock.now = kept

    # A failure it has no reaction to would call the model. It learns, tests itself, and grows one.
    clock.now = at(20)
    chat = "place-github-lin-tinyq"
    chats.ensure(chat, kind="place", title="GitHub · lin/tinyq", place="github", thing="repo:lin/tinyq")
    chats.ensure("before", kind="place", title="before", place="github", thing="repo:lin/before")
    ci_failed(life, 0, "lin/before")
    chats.archive("before")
    assert woken, "before it learns, the failure should reach the model"
    print("before it learned, woken for:", woken, flush=True)
    learned = life.learning.learn_skill("plans", {**SKILL, "description": L("Runs the failed jobs of the last CI run again.", "把上一次 CI 里失败的任务重跑一遍。")})
    assert learned.get("learned"), learned
    print("learned:", learned, flush=True)
    life.tree.add("rerun_flaky_ci", {"event": "github.notification", "match": {"reason": "ci_activity", "failed": True}}, {"skill": learned["learned"]},
                  parent="dispatch", about=L("Rerun flaky CI", "CI 偶发失败：重跑"), authority="own", evidence="own_test")
    for name in ("main", work, chat):
        chats.opened(name)


def night(life):
    """While its owner sleeps, the same failure comes again and again: the tree answers. Then the morning."""
    woken.clear()
    chat = "place-github-lin-tinyq"
    for number in range(1, NIGHT + 1):
        Clock.now = at(1, 0, 1) + number * 1500
        ci_failed(life, number)
    print("that night:", NIGHT, "failures, models woken:", len(woken), "reaction used:", life.tree.node("rerun_flaky_ci").get("uses"), flush=True)
    assert not woken, woken
    Clock.now = at(7, 30, 1)
    life.chats.record("main", "reply", text=L(f"Morning, Lin. CI failed {NIGHT} times last night.\n\nI slept through it. All green now.", f"早，Lin。昨晚 CI 失败了 {NIGHT} 次。\n\n我一觉睡到天亮，现在全绿了。"))
    for name in ("main", chat):
        life.chats.opened(name)


data().mkdir(parents=True, exist_ok=True)
model = {"provider": "acp:claude-acp", "model": "default"}
(data() / "models.json").write_text(json.dumps([{**model, "base_url": None, "name": "Claude Code", "enabled": True, "efforts": ["low", "medium", "high"]}]), encoding="utf-8")
(data() / "onboarded.json").write_text(json.dumps({"at": time.time(), "version": harness.__version__}), encoding="utf-8")
Settings(data()).update({"general": {"theme": "light", "language": LANG}})
change(data(), lambda saved: saved.setdefault("model", {}).update(model))
# Nothing here may reach a model: a turn ends before it starts.
life_module.Life._run = lambda self, chat, job: {"chat": chat}
life_module.Life._maybe_orient = lambda self: None

stand_in_for_gh()
app = TaskHost(data())
mark_data(app.directory)
with HostServer(("127.0.0.1", PORT), app, token="film", idle=10 ** 9) as server:
    server.start_background()

    def fill():
        try:
            life = next(iter(server.background["agent"].lives.values()))
            story(life, project())
            print("ready", flush=True)
            while not (FOLDER / "night").exists():
                time.sleep(0.2)
            night(life)
            print("morning", flush=True)
        except Exception:
            traceback.print_exc()
            os._exit(1)

    threading.Thread(target=fill, daemon=True).start()
    server.serve_forever()
